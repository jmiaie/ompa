"""
OMPA — Give your agent a memory it can write and cite
Core module integrating vault, palace, KG, hooks, classifier, and semantic search.
Supports single-vault (legacy) and dual-vault (shared + personal) architecture.
"""

import hashlib
import logging
import os
import re
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Any

import frontmatter

from ._sqlite import can_write
from .audit import utc_now
from .classifier import Classification, MessageClassifier
from .config import DualVaultConfig, IsolationMode, VaultTarget
from .governance import (
    AccessDeniedError,
    AccessPolicy,
    LegalHoldError,
    PointInTimeView,
    VaultGovernance,
    _note_tags,
    _path_hit,
    _redact_path,
    _resolved,
    apply_retention_vault,
    forget_vault,
    purge_index_paths,
    subject_regex,
)
from .hooks import HookManager, HookResult
from .keyword import KeywordIndex
from .knowledge_graph import KnowledgeGraph, ReadOnlyError
from .palace import Palace
from .provenance import body_excerpt, cite, read_note
from .semantic import (
    CHUNK_WORDS,
    EXCERPT_CHARS,
    LEGACY_FILE,
    META_FILE,
    SearchResult,
    SemanticIndex,
    min_similarity_setting,
    scan_vault,
)
from .temporal import (
    NoteDateCache,
    anchor_window,
    parse_reference_date,
    parse_relative_windows,
    parse_time_query,
    rerank_by_time,
)
from .trash import TRASH_ID, Trash, move_no_clobber, note_path_problem
from .vault import Note, Vault, _safe_resolve, is_excluded, walk_notes

logger = logging.getLogger(__name__)


def _name_excerpt(text: str) -> str:
    """The excerpt of a note-name match: the note body, stripped, first 200 characters.

    As ``Note.from_file`` gives it (``search_by_name``), from text read the way
    the index reads a note.
    """
    try:
        content = frontmatter.loads(text).content.strip()
    except Exception:  # frontmatter parsing failed: the raw text, as Note.from_file does
        content = text
    return content[:200]


def _text_as_indexed(raw: bytes) -> str | None:
    """The note's bytes as the search index reads them (``Path.read_text``), or None."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _index_root(vault_path: Path | str) -> Path:
    """The one spelling of a vault root that search-index keys are built from.

    ``Vault`` resolves its path and search checks the vault from there, so a
    note is indexed under its resolved absolute path.  Whatever else walks the
    vault for an index has to start from the same spelling: a vault opened as
    "." or "./vault" is the same vault, and a second spelling is a second copy
    of every note in the index.
    """
    return Path(vault_path).resolve()


def _index_key(vault_path: Path, note_path: Path) -> Path:
    """Path form used as the search-index key (matches a walk of ``_index_root``)."""
    root = _index_root(vault_path)
    try:
        return root / Path(note_path).resolve().relative_to(root)
    except ValueError:
        return Path(note_path)


def _same_place(path: Any) -> str:
    """One spelling per file, for keys shared between instances.

    A vault opened as "./vault", by its absolute path and through a symlink is
    one vault: its refresh clock and cached index must not be three.
    """
    if not isinstance(path, str | os.PathLike) or not str(path):
        return str(path)
    return os.path.realpath(path)


def _merged_type(a: str, b: str) -> str:
    """Match type of one note found twice: "hybrid" when found both ways."""
    prefix = "personal:" if a.startswith("personal:") else ""
    a, b = a.removeprefix("personal:"), b.removeprefix("personal:")
    if a == b or "name" in (a, b):
        return prefix + a
    return prefix + "hybrid"


def _chunk_evidence(hit: SearchResult) -> list[tuple[int | None, str | None]]:
    """All ranked chunks, including unverified hits with missing metadata."""
    if hit.merged_chunks:
        return hit.merged_chunks
    if hit.chunk_index is not None or hit.match_type.split(":")[-1] in ("semantic", "hybrid"):
        return [(hit.chunk_index, hit.chunk_sha256)]
    return []


def _one_per_note(results: list[SearchResult]) -> list[SearchResult]:
    """Each note once: its best-scoring result, with the match types merged.

    The index can hold a note under two spellings of its path (1.3.0 did
    after ``rebuild-index`` on a relative vault path; see the changelog),
    and the same note then filled two of three result slots (2026-12-11
    smoke test, L-O17 and L-O18).  Paths are compared resolved.
    """
    best: dict[str, SearchResult] = {}
    order: list[str] = []
    for r in results:
        key = _same_place(r.path)
        held = best.get(key)
        if held is None:
            best[key] = r
            order.append(key)
            continue
        keep, other = (r, held) if r.score > held.score else (held, r)
        # Keep the winner's excerpt and chunk location, but verify every
        # semantic contribution and retain the keyword transaction's text.
        keep.merged_chunks = _chunk_evidence(keep) + _chunk_evidence(other)
        if keep.merged_chunks and keep.indexed_text is None:
            keep.indexed_text = other.indexed_text
        keep.match_type = _merged_type(keep.match_type, other.match_type)
        best[key] = keep
    return [best[key] for key in order]


def _drawer_path(root: Path, drawer: str) -> str:
    """A palace drawer's note path, resolved (drawers hold absolute or vault-relative paths)."""
    path = Path(drawer)
    if not path.is_absolute():
        path = root / path
    try:
        return str(path.resolve())
    except OSError:
        return str(path)


def _valid_iso(value: str) -> bool:
    from datetime import date as _date

    try:
        _date.fromisoformat(value)
    except ValueError:
        return False
    return True


# A frontmatter block at the start of the content passed to Ompa.write.  The
# fence must be the first line and be closed; YAML that is not a mapping (a
# markdown horizontal rule above a paragraph, say) is left as body text.
_INLINE_FM_RE = re.compile(r"\A\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)

# Frontmatter keys OMPA sets itself.  An inline block cannot set them.
_MANAGED_FM_KEYS = frozenset({"vault"})


def _fm_date(value: Any) -> str | None:
    """A frontmatter date (YAML may parse it to ``date``/``datetime``) as text."""
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()[:10]
    return str(value).strip()


def _tag_list(value: Any) -> list[str]:
    """Tags from frontmatter or an argument: a list, or comma-separated text."""
    if value is None:
        return []
    if isinstance(value, str):
        value = value.split(",")
    elif not isinstance(value, list | tuple | set):
        value = [value]
    return [str(t).strip() for t in value if str(t).strip()]


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def split_inline_frontmatter(content: str) -> tuple[dict[str, Any], str]:
    """``(fields, body)`` for content that opens with a YAML frontmatter block.

    Agents often pass a whole note, header included, to ``write``.  The block
    used to be kept as body text, so the saved file had two ``---`` blocks and
    search excerpts showed the inner one.  The block is read with YAML's safe
    loader; content without one, or whose block is not a mapping or does not
    parse, is returned unchanged with no fields.
    """
    if not isinstance(content, str):
        return {}, content
    m = _INLINE_FM_RE.match(content)
    if not m:
        return {}, content
    import yaml

    try:
        fields = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return {}, content
    if fields is None:
        fields = {}
    if not isinstance(fields, dict):
        return {}, content
    return {str(k): v for k, v in fields.items()}, content[m.end() :].lstrip("\r\n")


# Bounds of Ompa.retrieve / ao_retrieve.
RETRIEVE_MAX_HITS = 5
RETRIEVE_MAX_CHARS = 4000
RETRIEVE_MAX_BUDGET = 12000

# A note or query above these is refused before it is indexed or matched.
# A 10 MB note was stored, and the next search with a 250 KB query did not
# return within 60 seconds (stdio MCP, full profile).
MAX_NOTE_CHARS = 1_000_000
MAX_QUERY_CHARS = 2_000


class Ompa:
    """
    Universal agent memory layer.

    Integrates:
    - Vault (obsidian-mind conventions: brain/work/org/perf folders, wikilinks)
    - Palace (MemPalace wings/rooms/closets/drawers metadata layer)
    - Knowledge Graph (temporal SQLite triples with validity windows)
    - Hooks (session_start, user_message, post_tool, pre_compact, stop)
    - Classifier (15 message types with routing hints)
    - Semantic Search (local sentence-transformers)

    Usage (single vault — legacy):
        ao = Ompa(vault_path="./workspace")

    Usage (dual vault):
        ao = Ompa(
            shared_vault_path="/shared/ompa-vault",
            personal_vault_path="~/.ompa-personal",
            isolation_mode="strict",
        )
    """

    MAX_NOTE_CHARS = MAX_NOTE_CHARS
    MAX_QUERY_CHARS = MAX_QUERY_CHARS

    def __init__(
        self,
        vault_path: str | Path = None,
        agent_name: str = "agent",
        enable_semantic: bool = True,
        embedding_backend=None,  # EmbeddingBackend protocol — e.g. NIMEmbeddingBackend
        # Dual-vault parameters
        shared_vault_path: str | Path = None,
        personal_vault_path: str | Path = None,
        isolation_mode: str = "strict",
        index_refresh_interval: float = 1.0,
        # Audit memory (see docs/AUDIT.md)
        principal: str | None = None,
        audit: bool | None = None,
        audit_key=None,
        # Date-aware ranking (opt-in; see ompa/temporal.py)
        temporal_ranking: bool = False,
        temporal_depth: int = 100,
        refresh_clock: dict | None = None,
        semantic_cache: dict | None = None,
        # Arguments added in 1.3.0 go after the 1.2.1 ones, so positional calls keep their meaning.
        # Time-aware query expansion and contextual keyword indexing (opt-in).
        time_expand: bool = False,
        contextual_index: bool = False,
        semantic_backend: str | None = None,  # "auto" | "lite"; None reads $OMPA_SEMANTIC_BACKEND
        semantic_min_similarity: float | None = None,  # None reads $OMPA_SEMANTIC_MIN_SIMILARITY
        read_only: bool = False,
    ):
        """
        Embedding args:
            embedding_backend: any object with ``encode(text)`` (see
                :class:`ompa.semantic.EmbeddingBackend`); overrides
                ``semantic_backend``.
            semantic_backend: ``"auto"`` (default: sentence-transformers if
                installed, else the lite backend if fastembed is installed,
                else keyword-only) or ``"lite"`` (fastembed on ONNX
                Runtime, no PyTorch; needs ``pip install "ompa[semantic-lite]"``).
                ``None`` reads ``$OMPA_SEMANTIC_BACKEND``.  Ignored when
                ``enable_semantic`` is False.
            semantic_min_similarity: least cosine similarity a note needs to
                be a semantic result.  Default: 0.15 for all-MiniLM-L6-v2 (the
                default and lite backends; see
                ``ompa.semantic.DEFAULT_MIN_SIMILARITY``), none for a custom
                ``embedding_backend``.  ``None`` reads
                ``$OMPA_SEMANTIC_MIN_SIMILARITY``; -1 turns it off.

        Index freshness args:
            index_refresh_interval: seconds between checks of the vault for
                notes edited outside OMPA (0 = check on every search).
            refresh_clock: a dict to share between instances over the same vault
                in one process, so that check runs once per interval for the
                process and not once per instance.  The MCP server builds an
                instance per tool call and passes one; without it, every search
                walked the whole vault first.
            semantic_cache: a dict to share between instances in one process,
                in which the loaded semantic index of each vault is kept.  An
                instance reuses the index found there if it still matches the
                files on disk, and otherwise loads it as usual.  The MCP
                server passes one; without it, every search by a new instance
                reads and parses the whole index first (32 ms at 10,000 notes).

        Audit-memory args:
            principal: user/agent/team id this instance acts as (ACL checks,
                audit actor, fact provenance).  Default: $OMPA_PRINCIPAL, else
                ``agent_name``.  Self-asserted: see docs/AUDIT.md threat model.
            audit: True = enable the hash-chained audit log (created + baseline
                on first use); False = off; None (default) = on iff the vault
                already has ``.palace/audit.sqlite3`` or ``.palace/acl.json``.
            audit_key: signer for entries/checkpoints: a key-file path
                (Ed25519 PEM needs the ``audit`` extra; otherwise an HMAC key)
                or a signer object.  Default: $OMPA_AUDIT_KEY_FILE if set.

        Date-aware ranking args (off by default):
            temporal_ranking: default for ``search(..., temporal=)``.
            temporal_depth: candidate results examined when a query refers to
                a point in time ("two weeks ago", "last Friday"); max 100.
            time_expand: default for ``search(..., time_expand=)``. Parses
                "in March", "before March", "last week" and similar into
                date windows and extra month-name query terms.
            contextual_index: prepend source, title and date to each note
                before keyword indexing. The note file is not modified.

        Read-only mode:
            read_only: refuse every operation that needs ``write`` or ``admin``
                permission, with or without an ``acl.json``, by raising
                :class:`ompa.ReadOnlyError`.  The vault has to exist; no
                folder, note, fact, palace entry or trash entry is created,
                changed or removed.  Two files under ``.palace/`` may still
                change: the search index, which is rebuilt from the notes and
                has to follow them for a search to find an edited note, and an
                audit log the vault already has, which records denials and
                exports.  See docs/guides/mcp.md#read-only-mode.
        """
        self.agent_name = agent_name
        self.read_only = bool(read_only)
        self.temporal_ranking = bool(temporal_ranking)
        self.temporal_depth = max(1, min(int(temporal_depth), 100))
        self.time_expand = bool(time_expand)
        self.contextual_index = bool(contextual_index)
        self._note_dates: NoteDateCache | None = None
        self._enable_semantic = enable_semantic
        # Seconds between automatic staleness checks of the semantic index on
        # search (0 = check on every search).  Writes through Ompa.write() are
        # indexed immediately regardless; this catches edits made outside OMPA.
        self.index_refresh_interval = index_refresh_interval
        self._last_refresh: dict[tuple[str, str], float] = (
            refresh_clock if refresh_clock is not None else {}
        )
        self._semantic_cache: dict[str, SemanticIndex] | None = semantic_cache
        if embedding_backend is not None and semantic_backend not in (None, "auto"):
            raise ValueError("pass either embedding_backend or semantic_backend, not both")
        if embedding_backend is None and enable_semantic:
            from .semantic_lite import resolve_backend

            embedding_backend = resolve_backend(semantic_backend)
        self._embedding_backend = embedding_backend  # optional custom backend
        # None: each index uses its model's default floor.
        self._min_similarity = min_similarity_setting(semantic_min_similarity)
        self._session_started = False
        self._last_classification: Classification | None = None

        # Dual-vault config
        self.dual_config = DualVaultConfig(
            isolation_mode=IsolationMode(isolation_mode),
        )

        if shared_vault_path and personal_vault_path:
            # Dual-vault mode
            self.dual_config.shared_path = Path(shared_vault_path).expanduser()
            self.dual_config.personal_path = Path(personal_vault_path).expanduser()
            self.vault_path = self.dual_config.shared_path  # primary for hooks

            # Shared vault systems
            self.vault = Vault(self.dual_config.shared_path, read_only)
            self.palace = Palace(self.dual_config.shared_path / ".palace", read_only)
            self.kg = KnowledgeGraph(
                db_path=str(self.dual_config.shared_path / ".palace" / "knowledge_graph.sqlite3"),
                read_only=read_only,
            )

            # Personal vault systems
            self.personal_vault = Vault(self.dual_config.personal_path, read_only)
            self.personal_palace = Palace(self.dual_config.personal_path / ".palace", read_only)
            self.personal_kg = KnowledgeGraph(
                db_path=str(self.dual_config.personal_path / ".palace" / "knowledge_graph.sqlite3"),
                read_only=read_only,
            )
        else:
            # Single-vault mode (legacy / backward compatible)
            self.vault_path = Path(vault_path or ".")
            self.vault = Vault(self.vault_path, read_only)
            self.palace = Palace(self.vault_path / ".palace", read_only)
            self.kg = KnowledgeGraph(
                db_path=str(self.vault_path / ".palace" / "knowledge_graph.sqlite3"),
                read_only=read_only,
            )
            self.personal_vault = None
            self.personal_palace = None
            self.personal_kg = None

        # Governance: audit chain + ACL + data policies, one context per vault
        self.principal = principal or os.environ.get("OMPA_PRINCIPAL") or agent_name
        signer = self._resolve_signer(audit_key)
        self._signer = signer
        self.gov = VaultGovernance(
            self.vault_path, self.principal, audit, signer, "shared", read_only
        )
        self.personal_gov: VaultGovernance | None = None
        if self.personal_kg is not None:
            self.personal_gov = VaultGovernance(
                self.dual_config.personal_path,
                self.principal,
                audit,
                signer,
                "personal",
                read_only,
            )
        for gov, kg in ((self.gov, self.kg), (self.personal_gov, self.personal_kg)):
            if gov is None:
                continue
            self._wire_kg(kg, gov)
            if gov.created:
                gov.baseline(kg)

        self.classifier = MessageClassifier()
        self.hooks = HookManager(self.vault_path, agent_name=self.agent_name)

        # Semantic search (lazy-loaded); annotated explicitly to help mypy
        self._semantic: SemanticIndex | None = None
        self._personal_semantic: SemanticIndex | None = None
        # BM25 keyword index over note content (stdlib SQLite FTS5; always on)
        self._keyword: KeywordIndex | None = None
        self._personal_keyword: KeywordIndex | None = None
        # What the last search() ran, per vault: see last_search_mode.
        self._search_modes: set[str] = set()

    # -------------------------------------------------------------------------
    # Governance plumbing
    # -------------------------------------------------------------------------

    @staticmethod
    def _resolve_signer(audit_key):
        if audit_key is None:
            env = os.environ.get("OMPA_AUDIT_KEY_FILE")
            audit_key = env or None
        if audit_key is None:
            return None
        if isinstance(audit_key, str | Path):
            from .audit import load_key

            return load_key(audit_key)
        return audit_key

    def _refuse_if_read_only(self, op: str) -> None:
        """For the writers that no permission covers (see VaultGovernance.require)."""
        if self.read_only:
            raise ReadOnlyError(f"this Ompa is read-only ({op})")

    def _wire_kg(self, kg: KnowledgeGraph, gov: VaultGovernance) -> None:
        kg.audit = gov.audit
        kg.guard = gov.kg_guard if gov.acl is not None or gov.read_only else None
        kg.agent = self.principal
        kg.hold_check = gov.check_hold_fact

    def _ctx(self, vault: str = "shared"):
        """(gov, kg, keyword, semantic attribute name, vault path) for a vault name."""
        if vault == "personal":
            if self.personal_gov is None:
                raise ValueError("no personal vault (not in dual-vault mode)")
            return (
                self.personal_gov,
                self.personal_kg,
                self.personal_keyword,
                "_personal_semantic",
                self.dual_config.personal_path,
            )
        if vault != "shared":
            raise ValueError(f"unknown vault {vault!r}")
        return self.gov, self.kg, self.keyword, "_semantic", self.vault_path

    def _govs(self, vaults: list[str] | None = None) -> list[str]:
        names = vaults or (["shared", "personal"] if self.personal_gov else ["shared"])
        return [n for n in names if n == "shared" or self.personal_gov is not None]

    @property
    def is_dual_vault(self) -> bool:
        """True if dual-vault mode is active."""
        return self.dual_config.is_dual_vault

    # Keyword indexes of vaults that are opened read-only and cannot be written
    # to (a read-only mount), kept for the life of the process: the MCP server
    # builds an Ompa per call and would otherwise index the vault every time.
    _memory_keyword: dict[tuple[str, bool], KeywordIndex] = {}

    def _open_keyword(self, root: Path) -> KeywordIndex:
        """The keyword index of the vault at ``root``: on disk, or in memory if it has to be."""
        db_path = root / ".palace" / "keyword_index.sqlite3"
        if not self.read_only or can_write(db_path):
            return KeywordIndex(db_path, contextual=self.contextual_index)
        key = (_same_place(db_path), self.contextual_index)
        held = self._memory_keyword.get(key)
        if held is None:
            held = KeywordIndex(db_path, contextual=self.contextual_index, in_memory=True)
            held.refresh(_index_root(root))
            self._memory_keyword[key] = held
        return held

    @property
    def keyword(self) -> KeywordIndex:
        """Lazy-open the BM25 keyword index (kept fresh by search/write)."""
        if self._keyword is None:
            self._keyword = self._open_keyword(self.vault_path)
        return self._keyword

    @property
    def personal_keyword(self) -> KeywordIndex | None:
        """Lazy-open the personal vault's keyword index (dual-vault mode only)."""
        if self._personal_keyword is None and self.dual_config.personal_path:
            self._personal_keyword = self._open_keyword(self.dual_config.personal_path)
        return self._personal_keyword

    # Vaults whose loaded semantic index a shared ``semantic_cache`` holds.
    SEMANTIC_CACHE_VAULTS = 4

    def _open_semantic(self, root: Path, keyword: KeywordIndex) -> SemanticIndex | None:
        """The semantic index of the vault at ``root``: loaded, or built if absent.

        With a ``semantic_cache``, an index another instance in this process
        left there is reused when it is the same embedding backend and still
        holds exactly what the files on disk hold.  Anything else written to
        those files since (another process, ``forget()``) fails that check and
        the index is loaded again.
        """
        index_path = root / ".palace" / "semantic_index"
        meta = index_path / META_FILE
        if self.read_only and not meta.exists() and not can_write(meta):
            # Nowhere to keep the vectors, and embedding every note on each
            # call is no substitute: search by keyword.
            return None
        cache = self._semantic_cache
        key = _same_place(index_path)
        if cache is not None:
            held = cache.get(key)
            if (
                held is not None
                and held._model_given is self._embedding_backend
                and held.in_step_with_disk()
            ):
                held.keyword_index = keyword
                # The floor is not set on the shared index: each instance
                # passes its own to search() (see ranked() in _search_vault).
                return held
            if cache.pop(key, None) is not None:
                # It may have held changes that were never saved (a write
                # updates a loaded index in memory).  The copy on disk is older,
                # so the vault has to be checked before the next ranking.
                self._changed_behind_semantic(None, keyword, root)
        index = SemanticIndex(
            index_path=index_path,
            embedding_backend=self._embedding_backend,
            keyword_index=keyword,
            min_similarity=self._min_similarity,
        )
        if not index.load_index():
            count = index.index_vault(_index_root(root))
            if count > 0:
                index.save_index()
        if cache is not None:
            while len(cache) >= self.SEMANTIC_CACHE_VAULTS:
                del cache[next(iter(cache))]  # the vault used longest ago
            cache[key] = index
        return index

    def _forget_cached_semantic(self, root: Path) -> None:
        """Drop a vault's index from the shared cache (after erasure or deletion)."""
        if self._semantic_cache is not None:
            self._semantic_cache.pop(_same_place(Path(root) / ".palace" / "semantic_index"), None)

    @property
    def semantic(self) -> SemanticIndex | None:
        """Lazy-load semantic index on first access."""
        if self._semantic is None and self._enable_semantic:
            self._semantic = self._open_semantic(self.vault_path, self.keyword)
        return self._semantic

    @property
    def personal_semantic(self) -> SemanticIndex | None:
        """Lazy-load personal semantic index."""
        if (
            self._personal_semantic is None
            and self._enable_semantic
            and self.dual_config.personal_path
        ):
            self._personal_semantic = self._open_semantic(
                self.dual_config.personal_path, self.personal_keyword
            )
        return self._personal_semantic

    # -------------------------------------------------------------------------
    # Lifecycle Hooks
    # -------------------------------------------------------------------------

    def session_start(self) -> HookResult:
        """
        Run session start hook.
        Loads ~2K tokens: vault listing, North Star, active work, palace wings, KG stats.
        Auto-populates KG from vault if empty (not in read-only mode).
        Builds semantic index if missing.
        """
        # Auto-populate KG if empty
        try:
            kg_stats = self.kg.stats()
            if kg_stats["triple_count"] == 0 and not self.read_only:
                with self.gov.txn():
                    count = self.kg.populate_from_vault(self.vault_path)
                logger.info("Auto-populated KG with %d triples on session start", count)
        except Exception as e:
            logger.debug("KG auto-population skipped: %s", e)

        # Trigger semantic index build if needed (lazy property handles this)
        if self._enable_semantic:
            try:
                _ = self.semantic  # triggers lazy build
            except Exception as e:
                logger.debug("Semantic index build skipped: %s", e)

        result = self.hooks.run_session_start(self)
        self._session_started = True
        return result

    def handle_message(self, message: str) -> HookResult:
        """
        Handle a user message.
        Classifies the message and returns routing hints (~100 tokens).
        """
        result = self.hooks.run_user_message(message, self)
        if result.success:
            self._last_classification = self.classifier.classify(message)
        return result

    def post_tool(self, tool_name: str, tool_input: dict) -> HookResult:
        """
        Run post-tool hook after tool use.
        Validates writes, auto-adds to palace, updates KG + search index.
        """
        result = self.hooks.run_post_tool(tool_name, tool_input, self)

        # Auto-update on file writes
        if tool_name in ("write", "edit", "create_file"):
            file_path = tool_input.get("file_path") or tool_input.get("path")
            located = self._locate_in_vaults(file_path) if file_path else None
            if located is None:
                if file_path:
                    # The agent edits files all over the disk.  Only notes that
                    # live in a vault belong in its graph and search index.
                    logger.debug("post_tool: %s is outside the vault(s); not indexed", file_path)
                return result
            vault, path = located
            gov, kg, keyword, sem_attr, root = self._ctx(vault)
            # Raises AccessDeniedError (logged) if this principal may not write here
            gov.require("write", "post_tool:" + tool_name, path)
            palace = self.palace if vault == "shared" else self.personal_palace
            self._auto_add_to_palace(str(path), palace)
            with gov.txn():
                self._auto_update_kg(path, kg, root)
                if gov.audit is not None and path.suffix == ".md" and path.exists():
                    gov.log_note("note.observed", path, {"tool": tool_name})
            self._auto_update_index(path, keyword, getattr(self, sem_attr), root)

        return result

    def _locate_in_vaults(self, file_path: str | Path) -> tuple[str, Path] | None:
        """``(vault name, path)`` if ``file_path`` is inside one of this instance's vaults.

        A relative path is tried as given (relative to the working directory)
        and then relative to each vault root.
        """
        raw = Path(file_path)
        roots = [("shared", self.vault.vault_path)]
        if self.personal_vault is not None:
            roots.append(("personal", self.personal_vault.vault_path))
        candidates = [raw] if raw.is_absolute() else [raw, *(root / raw for _, root in roots)]
        # A relative path names a file in whichever vault has it.  The first
        # vault it could belong to used to win, so a note that exists only in
        # the personal vault was looked for in the shared one and never found.
        fallback: tuple[str, Path] | None = None
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            for name, root in roots:
                if resolved != root and root in resolved.parents:
                    if resolved.exists():
                        return name, resolved
                    fallback = fallback or (name, resolved)
        return fallback

    def pre_compact(self, transcript: str) -> HookResult:
        """Run pre-compact hook before context compaction."""
        self._refuse_if_read_only("pre_compact")
        return self.hooks.run_pre_compact(transcript, self)

    def stop(self) -> HookResult:
        """Run stop hook (wrap-up checklist)."""
        result = self.hooks.run_stop(self)
        for sem in (self._semantic, self._personal_semantic):
            if sem is not None:
                try:
                    sem.flush()
                except Exception as e:
                    logger.debug("Semantic index flush failed: %s", e)
        self._session_started = False
        return result

    def wrap_up(self) -> HookResult:
        """Alias for stop()."""
        return self.stop()

    def standup(self) -> HookResult:
        """Alias for session_start()."""
        return self.session_start()

    # -------------------------------------------------------------------------
    # Auto palace population
    # -------------------------------------------------------------------------

    def _auto_add_to_palace(self, file_path: str, palace: Palace | None = None) -> None:
        """Auto-add a written file to the palace metadata layer."""
        path = Path(file_path)
        palace = self.palace if palace is None else palace
        if path.suffix != ".md":
            return

        try:
            # Determine wing and room from path
            parts = path.parts
            if "brain" in parts:
                wing = "brain"
                room = path.stem.lower().replace(" ", "-")
            elif "work" in parts:
                wing = "work"
                room = path.stem.lower().replace(" ", "-")
            elif "org" in parts and "people" in parts:
                wing = path.stem  # person name
                room = "context"
            else:
                return

            palace.create_room(wing, room)
            palace.link_drawer(wing, room, str(path))
        except Exception as e:
            logger.debug("Palace auto-add failed for %s: %s", file_path, e)

    def _auto_update_kg(
        self, path: Path, kg: KnowledgeGraph | None = None, root: Path | None = None
    ) -> None:
        """Auto-update knowledge graph when a note is written/edited."""
        if path.suffix != ".md":
            return
        try:
            kg = self.kg if kg is None else kg
            added = kg.populate_from_note(path, root or self.vault_path)
            if added > 0:
                logger.debug("KG updated: %d triples from %s", added, path.name)
        except Exception as e:
            logger.debug("KG auto-update failed for %s: %s", path, e)

    _UNSET: Any = object()

    # Where write() files a note it was given no path for and cannot classify.
    UNFILED_FOLDER = "brain/"

    def _auto_update_index(
        self,
        path: Path,
        keyword: KeywordIndex | None = None,
        semantic: SemanticIndex | None = _UNSET,
        root: Path | None = None,
    ) -> None:
        """Incrementally update the search indexes when a note is written/edited."""
        if path.suffix != ".md":
            return
        # an empty KeywordIndex is falsy (it defines __len__): compare with None
        keyword = self.keyword if keyword is None else keyword
        if semantic is self._UNSET:
            semantic = self._semantic
        key = _index_key(root or self.vault_path, path)
        try:
            keyword.update_file(key)
        except Exception as e:
            logger.debug("Keyword index update failed for %s: %s", path, e)
        if not self._enable_semantic:
            semantic = None  # not followed here: the next search has to catch up
        try:
            if semantic is not None:
                semantic.update_file(key)
                logger.debug("Search index updated for %s", path.name)
        except Exception as e:
            logger.debug("Index auto-update failed for %s: %s", path, e)
        self._changed_behind_semantic(semantic, keyword, root or self.vault_path)

    # -------------------------------------------------------------------------
    # Classification
    # -------------------------------------------------------------------------

    def classify(self, message: str) -> Classification:
        """Classify a user message."""
        return self.classifier.classify(message)

    def get_routing_hint(self, message: str) -> str:
        """Get a one-line routing hint for a message."""
        return self.classifier.get_routing_hint(message)

    @property
    def last_classification(self) -> Classification | None:
        """Get the last classification result."""
        return self._last_classification

    # -------------------------------------------------------------------------
    # Search
    # -------------------------------------------------------------------------

    def search(
        self,
        query: str,
        limit: int = 5,
        hybrid: bool = True,
        wing: str = None,
        room: str = None,
        vaults: list[str] = None,
        citations: bool = True,
        temporal: bool | None = None,
        reference_date=None,
        time_expand: bool | None = None,
        event_anchors: bool = False,
    ) -> list[SearchResult]:
        """
        Search the vault(s) semantically.

        Args:
            query: Search query, at most ``MAX_QUERY_CHARS`` characters
            limit: Max results
            hybrid: Use hybrid (semantic + keyword) search
            wing: Filter by palace wing
            room: Filter by palace room
            vaults: Which vaults to search. Options: ["shared"], ["personal"],
                    ["shared", "personal"]. Default: ["shared"] in dual mode,
                    or the single vault in legacy mode.
            citations: attach a provenance ``citation`` to each result (path,
                    line/byte span, content_sha256, author, recorded_at,
                    valid_from/valid_to; see ompa.provenance).
            temporal: date-aware ranking (default: the ``temporal_ranking``
                constructor option, off).  Point-in-time references in the
                query ("3 weeks ago", "last Tuesday", "yesterday", "last
                weekend", "last week", "last month") are resolved against
                ``reference_date`` and notes whose frontmatter ``date`` falls
                in that window are boosted by reciprocal rank fusion.
                Duration ranges ("past few months") are ignored; queries
                without a reference return exactly the normal ranking.
            reference_date: "YYYY-MM-DD", "YYYY/MM/DD" or a date (default today).
            time_expand: also parse explicit dates ("in March", "March 2023",
                "2023-03-15") and before/after/until/since applied to them.
                Matching notes are boosted the same way as ``temporal``.
                Month names the query does not already contain are appended
                for keyword matching (so "last week" can match a note indexed
                with its month). A query with no time reference returns the
                normal ranking. When this is on it replaces ``temporal`` for
                that query, because "before last week" must not also boost
                last week itself.
            event_anchors: with ``time_expand``, resolve "before the trip"
                style phrases by searching the phrase and boosting notes dated
                in the 45 days before the earliest dated hit. Off by default.

        Raises AccessDeniedError (logged to the audit chain) if the principal
        may not read a requested vault. Raises ValueError if ``query`` is longer
        than ``MAX_QUERY_CHARS``.
        """
        if isinstance(query, str) and len(query) > self.MAX_QUERY_CHARS:
            raise ValueError(f"query exceeds {self.MAX_QUERY_CHARS} characters")
        self._search_modes = set()
        # Determine which vaults to search
        if not self.is_dual_vault:
            vaults = ["shared"]  # single vault acts as shared
        elif vaults is None:
            vaults = ["shared"]
        for name in vaults:
            if name == "shared":
                self.gov.require("read", "search")
            elif name == "personal" and self.personal_gov is not None:
                self.personal_gov.require("read", "search")

        if temporal is None:
            temporal = self.temporal_ranking
        if time_expand is None:
            time_expand = self.time_expand
        windows = []
        query_used = query
        if time_expand:
            ref = parse_reference_date(reference_date)
            parsed = parse_time_query(query, ref, event_anchors=event_anchors)
            windows = list(parsed.windows)
            if parsed.expansions:
                query_used = query + " " + " ".join(parsed.expansions)
            if event_anchors and parsed.anchors:
                windows.extend(self._anchor_windows(parsed.anchors, hybrid, wing, room, vaults))
        elif temporal:
            windows = parse_relative_windows(query, parse_reference_date(reference_date))

        results = self._gather(query_used, limit, hybrid, wing, room, vaults)
        if windows:
            pool = self._gather(
                query_used, max(limit, self.temporal_depth), hybrid, wing, room, vaults
            )
            results = rerank_by_time(results, pool, windows, self._note_date, limit)
        for r in results:
            self._finish_result(r, query, query_used, citations)
        return results

    def _gather(
        self,
        query: str,
        limit: int,
        hybrid: bool,
        wing: str | None,
        room: str | None,
        vaults: list[str],
    ) -> list[SearchResult]:
        """Search each requested vault, merge by score, keep the top *limit*.

        Each note comes once (see :func:`_one_per_note`).  When that removed
        results and fewer than *limit* remain, the vaults are asked once more
        for as many extra results as were removed.
        """
        fetch = limit
        for _ in range(2):
            found = self._gather_once(query, fetch, hybrid, wing, room, vaults)
            unique = _one_per_note(found)
            if len(unique) >= limit or len(unique) == len(found):
                break
            fetch = limit + len(found) - len(unique)
        unique.sort(key=lambda r: r.score, reverse=True)
        return unique[:limit]

    def _gather_once(
        self,
        query: str,
        limit: int,
        hybrid: bool,
        wing: str | None,
        room: str | None,
        vaults: list[str],
    ) -> list[SearchResult]:
        """Results of each requested vault, *limit* per vault, not merged."""
        all_results = []

        # Search shared vault
        if "shared" in vaults:
            all_results.extend(
                self._search_vault(
                    self.vault, self.semantic, query, limit, hybrid, wing, room, self.keyword
                )
            )

        # Search personal vault
        if "personal" in vaults and self.personal_vault:
            personal_results = self._search_vault(
                self.personal_vault,
                self.personal_semantic,
                query,
                limit,
                hybrid,
                wing,
                room,
                self.personal_keyword,
            )
            # Tag personal results
            for r in personal_results:
                r.match_type = f"personal:{r.match_type}"
            all_results.extend(personal_results)
        return all_results

    def _anchor_windows(
        self,
        anchors: tuple[tuple[str, str], ...] | list[tuple[str, str]],
        hybrid: bool,
        wing: str | None,
        room: str | None,
        vaults: list[str],
    ) -> list[tuple]:
        """Date windows for ``before <event>`` phrases, from the earliest dated hit."""
        found = []
        for kind, phrase in anchors:
            hits = self.search(
                phrase,
                limit=5,
                hybrid=hybrid,
                wing=wing,  # type: ignore[arg-type]
                room=room,  # type: ignore[arg-type]
                vaults=vaults,
                citations=False,
                temporal=False,
                time_expand=False,
            )
            dates = [d for d in (self._note_date(h.path) for h in hits) if d is not None]
            if not dates:
                continue
            window = anchor_window(kind, min(dates))
            if window is not None:
                found.append(window)
        return found

    def retrieve(
        self,
        query: str,
        limit: int = 3,
        max_chars: int = 1500,
        budget_chars: int = 4000,
        **search_kwargs,
    ) -> dict:
        """Search, then read a bounded slice of each hit.

        ``limit`` is at most 5, ``max_chars`` at most 4000 per hit, and
        ``budget_chars`` at most 12000 across the call. The slice is the note
        body with YAML frontmatter removed. Paths outside this instance's
        vaults are skipped.

        When a requested value was outside those bounds, the result has a
        ``note`` saying what was used instead (1.3.0 applied the caps
        silently: a request for 10 hits returned 5 with no word why).
        """
        asked = {"limit": limit, "max_chars": max_chars, "budget_chars": budget_chars}
        limit = max(1, min(int(limit), RETRIEVE_MAX_HITS))
        max_chars = max(1, min(int(max_chars), RETRIEVE_MAX_CHARS))
        budget_chars = max(1, min(int(budget_chars), RETRIEVE_MAX_BUDGET))
        used = {"limit": limit, "max_chars": max_chars, "budget_chars": budget_chars}
        hits = self.search(query, limit=limit, **search_kwargs)
        remaining = budget_chars
        out = []
        for hit in hits:
            if remaining <= 0:
                break
            text, truncated, note_date = self._bounded_note(hit.path, min(max_chars, remaining))
            if text is None:
                continue
            remaining -= len(text)
            out.append(
                {
                    "path": hit.path,
                    "score": hit.score,
                    "type": hit.match_type,
                    "date": note_date,
                    "text": text,
                    "truncated": truncated,
                    "citation": hit.citation,
                }
            )
        result = {
            "query": query,
            "hits": out,
            "budget_chars": budget_chars,
            "read_chars": budget_chars - remaining,
        }
        changed = [
            f"{key} {asked[key]} was {'capped' if int(asked[key]) > used[key] else 'raised'} "
            f"to {used[key]}"
            for key in used
            if int(asked[key]) != used[key]
        ]
        if changed:
            result["note"] = (
                "; ".join(changed)
                + f" (the most is {RETRIEVE_MAX_HITS} hits, {RETRIEVE_MAX_CHARS} characters "
                f"per hit, {RETRIEVE_MAX_BUDGET} in total)."
            )
        return result

    def _bounded_note(self, path: str, n: int) -> tuple[str | None, bool, str | None]:
        """``(body slice, truncated, frontmatter date)`` or ``(None, ...)`` if unreadable."""
        try:
            resolved = Path(path).resolve()
        except (OSError, RuntimeError):
            return None, False, None
        roots = [self.vault.vault_path.resolve()]
        if self.personal_vault is not None:
            roots.append(self.personal_vault.vault_path.resolve())
        if not any(resolved == root or root in resolved.parents for root in roots):
            return None, False, None
        if not resolved.is_file():
            return None, False, None
        try:
            raw = resolved.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None, False, None
        note_date = None
        body = raw
        if raw.lstrip("\ufeff").startswith("---"):
            stripped = raw.lstrip("\ufeff")
            end = stripped.find("\n---", 3)
            if end != -1:
                header = stripped[:end]
                body = stripped[end + 4 :].lstrip("\n")
                m = re.search(r"^date\s*:\s*['\"]?(\d{4}-\d{2}-\d{2})", header, re.MULTILINE)
                if m:
                    note_date = m.group(1)
        text = body[:n]
        return text, len(body) > n, note_date

    def _note_date(self, path: str):
        """Frontmatter ``date`` of a note inside one of this instance's vaults (cached)."""
        if self._note_dates is None:
            roots = [self.vault.vault_path]
            if self.personal_vault is not None:
                roots.append(self.personal_vault.vault_path)
            self._note_dates = NoteDateCache(roots)
        return self._note_dates.get(path)

    def _finish_result(
        self, r: SearchResult, query: str, excerpt_query: str, citations: bool
    ) -> None:
        """Make one hit's excerpt, and its citation, describe the note as it is now.

        The note is read once.  Search excerpts come from the search index, which
        follows the notes by modification time and size, and at most once per
        ``index_refresh_interval``: an edit in the last moment, or a same-size edit
        that keeps the modification time, leaves the indexed text behind.  The
        indexed text is compared with the file, and when they differ the excerpt
        is built from the file instead.  The excerpt and the citation's
        ``content_sha256`` then come from the same bytes.
        """
        try:
            raw, st = read_note(r.path)
        except OSError:
            # Deleted or unreadable: the excerpt stays as indexed, and there is
            # no citation (cite returns None for a file it cannot read).
            r.content_excerpt = body_excerpt(r.path, r.content_excerpt, r.chunk_index)
            return
        text = _text_as_indexed(raw)
        behind = self._indexed_text_behind(r, text)
        shown = (
            text
            if text is not None
            else raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        )
        if r.match_type.split(":")[-1] == "name":
            # Always from this read, so the excerpt and the hash are the same bytes.
            r.content_excerpt = _name_excerpt(shown)
        elif behind or behind is None:
            # Behind, or not checkable: the excerpt comes from the file.
            r.content_excerpt = self._excerpt_of_current(r, shown, excerpt_query)
        r.content_excerpt = body_excerpt(r.path, r.content_excerpt, r.chunk_index, text=shown)
        if not citations:
            return
        personal = r.match_type.startswith("personal:")
        gov = self.personal_gov if personal else self.gov
        sem = self._personal_semantic if personal else self._semantic
        recorded = None
        if gov is not None and gov.audit is not None:
            recorded = gov.audit.index_get("note", gov.rel(r.path))
        try:
            r.citation = cite(
                r.path,
                chunk_index=r.chunk_index,
                excerpt=r.content_excerpt,
                query=query,
                indexed_sig=sem.file_mtimes.get(r.path) if sem is not None else None,
                recorded=recorded,
                raw=raw,
                stat_result=st,
            )
        except Exception as e:  # provenance must never break retrieval
            logger.debug("Citation failed for %s: %s", r.path, e)
        if (behind or behind is None) and r.citation is not None:
            # The score may come from the older text, as after any edit the
            # index has not followed; a same-size edit with the old
            # modification time does not show in the stored signature.
            r.citation["stale"] = True

    def _indexed_text_behind(self, r: SearchResult, text: str | None) -> bool | None:
        """Whether the text this hit's excerpt came from is older than the file.

        ``text`` is the note as the index reads it, or None if it is not UTF-8
        (the index skips such a note and keeps what it held before).  True or
        False when that can be told; None when the indexed text could not be
        checked (the keyword index failed), in which case the caller builds the
        excerpt from the file.

        A hit with a chunk excerpt (semantic, or hybrid found by the semantic
        side) is compared with the same chunk of the current file, whatever the
        keyword index holds: the two indexes can be behind at different times.
        A keyword excerpt is compared with the text the keyword index held when
        the hit was ranked, read in the same transaction (``indexed_text``).
        """
        kind = r.match_type.split(":")[-1]
        if kind == "name":
            # Read from the file when the search ran, but possibly before this
            # result's own read: compare, so an edit in between is noticed.
            return r.content_excerpt != _name_excerpt(text) if text is not None else True
        if text is None:
            return True
        behind = self._chunk_behind(r, text) if kind != "keyword" else False
        if behind or kind == "semantic":
            return behind
        stored = r.indexed_text
        if stored is None:
            personal = r.match_type.startswith("personal:")
            keyword = self.personal_keyword if personal else self._keyword
            if keyword is None:
                keyword = self.keyword
            try:
                available, stored = keyword.indexed_note(r.path)
            except (sqlite3.Error, OSError) as e:  # locked, closed or damaged index
                logger.debug("Indexed text of %s could not be read: %s", r.path, e)
                return None
            if not available:
                # No full-text index: keyword search scans the files themselves.
                return behind if r.chunk_index is not None else False
            if stored is None:
                return True
        if stored == text:
            return behind
        from .context import extractive_context

        if stored == extractive_context(r.path, text) + text:
            return behind
        return True

    @staticmethod
    def _chunk_behind(r: SearchResult, text: str) -> bool:
        """Whether any ranked chunk differs from its counterpart in ``text``.

        Only matched chunks are checked.  A change elsewhere in the note
        does not make a semantic hit stale here; a keyword or hybrid hit is
        also compared by the whole stored note text.

        The index stores a SHA-256 of the full chunk text, so an edit past the
        300 characters kept for display is caught too.

        A semantic index written before that hash was stored (a legacy
        pre-digest index) keeps only the 300-character excerpt of each chunk.
        The rest of the chunk cannot be checked, so any hit with a chunk from
        such an index is reported as behind (``stale: true``): semantic and
        hybrid hits, including those from a personal vault.  Its full-chunk
        freshness is unverified, even when the shown part matches and even when
        the keyword index holds the current note, because the keyword index
        says nothing about the stored semantic vector.  The excerpt is then
        built from the current file, and nothing is written.  An explicit
        rebuild by a writable instance (``ao rebuild-index``, or
        ``Ompa.rebuild_index()``) stores the chunk hashes, and full-chunk
        verification applies from then on.  Read-only mode never rebuilds or
        writes the index for this.

        A keyword-only hit has no chunk index and is still compared only with
        the text the keyword index stored.
        """
        from .semantic import _chunk_texts

        evidence = _chunk_evidence(r)
        if not evidence:
            return False
        chunks = dict(_chunk_texts(text))
        for index, digest in evidence:
            if index is None or digest is None or index not in chunks:
                return True
            if digest != hashlib.sha256(chunks[index].encode("utf-8")).hexdigest():
                return True
        return False

    def _excerpt_of_current(self, r: SearchResult, text: str, query: str) -> str:
        """The excerpt for this hit, built from the note's current text."""
        if r.chunk_index is not None:
            from .semantic import _chunk_texts

            chunks = dict(_chunk_texts(text))
            chunk = chunks.get(r.chunk_index)
            if chunk is None:
                # The note is shorter now: show its start.
                chunk = " ".join(text.split()[:CHUNK_WORDS])
            return chunk[:EXCERPT_CHARS] + "..." if len(chunk) > EXCERPT_CHARS else chunk
        personal = r.match_type.startswith("personal:")
        keyword = self.personal_keyword if personal else self._keyword
        if keyword is None:
            keyword = self.keyword
        return keyword.snippet_of(text, query)

    def _search_vault(
        self,
        vault: Vault,
        semantic: SemanticIndex | None,
        query: str,
        limit: int,
        hybrid: bool,
        wing: str = None,
        room: str = None,
        keyword: KeywordIndex | None = None,
    ) -> list[SearchResult]:
        """Search a single vault.

        Hybrid (semantic + BM25, RRF-fused) when the semantic extra is available,
        BM25 keyword search over note content otherwise, and note-name matching
        as a last resort (e.g. SQLite without FTS5, or no keyword hit).
        """
        self._maybe_refresh(semantic, vault.vault_path, keyword)
        filtering = bool(wing or room)

        def ranked(n: int) -> list[SearchResult]:
            if semantic is not None and semantic.available and semantic.chunks:
                found = semantic.search(
                    query,
                    n,
                    hybrid,
                    max_limit=max(n, 100),
                    min_similarity=semantic.floor_for(self._min_similarity),
                )
                self._search_modes.add(semantic.last_mode)
                return found
            if keyword is not None and keyword.available:
                self._search_modes.add("keyword")
                return keyword.search(query, n, max_limit=max(n, 100))
            self._search_modes.add("name")
            return []

        # Match against the path inside the vault.  The absolute path was
        # used before, so a vault stored under ".../Orion/..." matched every
        # note for wing="Orion"; and when nothing matched, the unfiltered
        # results were returned as if they were in that wing.
        def inside(r: SearchResult) -> str:
            try:
                return Path(r.path).resolve().relative_to(vault.vault_path).as_posix().lower()
            except (ValueError, OSError):
                return r.path.lower()

        def kept(found: list[SearchResult]) -> list[SearchResult]:
            if not filtering:
                return found
            return [
                r
                for r in found
                if (not wing or wing.lower() in inside(r))
                and (not room or room.lower() in inside(r))
            ]

        # A filter is applied after ranking, so look further down the ranking,
        # and keep going while it is the depth that is short rather than the
        # vault: with a hundred better-ranked notes in other wings, the first
        # hundred results held none from the wing asked for and the search
        # returned nothing.
        fetch = max(limit * 10, 50) if filtering else limit
        results = ranked(fetch)
        while filtering and len(kept(results)) < limit and len(results) >= fetch:
            fetch *= 8
            results = ranked(fetch)

        if not results:
            notes = vault.search_by_name(query)
            results = [
                SearchResult(
                    path=str(n.path),
                    content_excerpt=n.content[:200],
                    score=1.0,
                    match_type="name",
                )
                for n in (notes if filtering else notes[:fetch])
            ]

        return kept(results)[:limit] if filtering else results

    def _maybe_refresh(
        self,
        semantic: SemanticIndex | None,
        vault_path: Path,
        keyword: KeywordIndex | None = None,
    ) -> None:
        """Re-index new/changed/deleted notes if the last check is old enough.

        One directory walk is shared by the semantic and keyword indexes.
        """
        now = time.monotonic()
        # Keyed by where the indexes live, so instances that share a clock and a
        # vault share the check.  A refresh is saved, so the next instance loads it.
        key = (
            _same_place(getattr(semantic, "index_path", id(semantic)))
            if semantic is not None
            else "",
            _same_place(getattr(keyword, "db_path", id(keyword))) if keyword is not None else "",
        )
        last = self._last_refresh.get(key)
        if last is not None and now - last < self.index_refresh_interval:
            return
        self._last_refresh[key] = now
        try:
            snapshot = scan_vault(vault_path)
        except Exception as e:
            logger.debug("Vault scan for index refresh failed: %s", e)
            return
        for index in (keyword, semantic):
            if index is None:
                continue
            try:
                changes = index.refresh(vault_path, snapshot=snapshot)
                if any(changes.values()):
                    logger.debug("%s refreshed: %s", type(index).__name__, changes)
            except Exception as e:
                logger.debug("Index refresh skipped: %s", e)

    def _changed_behind_semantic(
        self, semantic: SemanticIndex | None, keyword: KeywordIndex | None, root: Path
    ) -> None:
        """A note changed and the semantic index was not loaded to follow it.

        Forget when this vault was last checked, so the next search checks it
        before ranking.  Instances that share a refresh clock (the MCP server
        builds one ``Ompa`` per call) would otherwise search inside the
        interval with the note's old embedding, or none: found by keyword but
        ranked without its meaning, and a deleted note still returned.  With
        no semantic index on disk there is nothing to catch up, because the
        keyword index was updated in place.  ``enable_semantic`` on this
        instance does not decide it: the MCP write tool turns it off, and the
        next search, with it on, loads the index this write left behind.
        """
        if semantic is not None:
            return
        index_dir = Path(root) / ".palace" / "semantic_index"
        if not ((index_dir / META_FILE).exists() or (index_dir / LEGACY_FILE).exists()):
            return
        db = _same_place(getattr(keyword, "db_path", ""))
        for key in [k for k in self._last_refresh if k[1] == db]:
            del self._last_refresh[key]

    @property
    def last_search_mode(self) -> str | None:
        """Which search the last :meth:`search` (or :meth:`retrieve`) ran.

        ``"hybrid"`` (semantic + keyword), ``"semantic"`` (``hybrid=False``),
        ``"keyword"`` or ``"name"`` (note names only: SQLite without FTS5);
        the most capable one when several vaults were searched.  None before
        the first search.
        """
        for mode in ("hybrid", "semantic", "keyword", "name"):
            if mode in self._search_modes:
                return mode
        return None

    def semantic_unavailable_reason(self) -> str | None:
        """Why semantic search is not available, or None when it is.

        ``"disabled"`` (``enable_semantic=False``), ``"not_installed"`` (no
        embedding package: neither ``ompa[semantic]`` nor
        ``ompa[semantic-lite]``) or ``"model_failed"`` (installed, but the
        model could not be loaded; the log says why).
        """
        if not self._enable_semantic:
            return "disabled"
        semantic = self._semantic if self._semantic is not None else self.semantic
        if semantic is not None and semantic.available:
            return None
        if self._embedding_backend is None:
            from .semantic_lite import installed

            if not installed("sentence_transformers"):
                return "not_installed"
        return "model_failed"

    def qsearch(self, query: str, limit: int = 5) -> list[SearchResult]:
        """QMD-style semantic search. Convenience method."""
        return self.search(query, limit, hybrid=True)

    def rebuild_index(self) -> int:
        """Rebuild the search indexes (keyword, and semantic when enabled).

        Returns the number of notes indexed.
        """
        self.gov.require("write", "rebuild_index")
        # Not ``self.vault_path``: that is the path as the caller gave it.  A
        # vault opened by a relative path was indexed here under relative
        # paths, and the next search added every note again under its
        # absolute path.
        root = self.vault.vault_path
        keyword_count = self.keyword.index_vault(root)
        semantic = self.semantic  # access property once; narrows Optional
        if semantic is None:
            return keyword_count
        semantic.clear()
        count = semantic.index_vault(root)
        semantic.save_index()
        return count or keyword_count

    # -------------------------------------------------------------------------
    # Validation
    # -------------------------------------------------------------------------

    def validate_write(self, file_path: str) -> dict:
        """Validate a markdown file for frontmatter and wikilinks."""
        return self.vault.validate_write(file_path)

    # -------------------------------------------------------------------------
    # Vault Management
    # -------------------------------------------------------------------------

    def get_stats(self) -> dict:
        """Get vault statistics."""
        return self.vault.get_stats()

    def has_notes(self, vaults: list[str] | None = None) -> bool:
        """True if any vault :meth:`search` would read holds at least one note.

        Stops at the first note found, so it is cheap even on a large vault.
        Used to tell an empty vault apart from a query that matched nothing.
        """
        if not self.is_dual_vault or vaults is None:
            vaults = ["shared"]
        targets = []
        if "shared" in vaults:
            targets.append(self.vault)
        if "personal" in vaults and self.personal_vault:
            targets.append(self.personal_vault)
        return any(next(walk_notes(v.vault_path, None), None) is not None for v in targets)

    def find_orphans(self) -> list:
        """Find notes with no wikilinks."""
        return self.vault.find_orphans()

    def update_brain(self, note_name: str, content: str, append: bool = False) -> None:
        """Update a brain note and sync to KG + search index."""
        brain_path = self.vault.config.brain_folder / f"{note_name}.md"
        self.gov.require("write", "update_brain", f"brain/{note_name}")
        existed = brain_path.exists()
        if existed and not append:
            self.gov.check_hold_note(brain_path, "overwrite")
        with self.gov.txn():
            self.vault.update_brain_note(note_name, content, append)

            # Sync brain note to KG and search index
            if brain_path.exists():
                self._auto_update_kg(brain_path)
                self.gov.log_note("note.edit" if existed else "note.write", brain_path)
        if brain_path.exists():
            self._auto_update_index(brain_path)
            self._auto_add_to_palace(str(brain_path))

    def get_brain_note(self, name: str) -> object | None:
        """Get a brain note by name."""
        self.gov.require("read", "get_brain_note", f"brain/{name}")
        return self.vault.get_brain_note(name)

    # -------------------------------------------------------------------------
    # Palace shortcuts
    # -------------------------------------------------------------------------

    def palace_build(self) -> int:
        """Auto-build palace metadata from vault structure."""
        return self.palace.auto_build_from_vault(self.vault_path)

    # -------------------------------------------------------------------------
    # KG shortcuts
    # -------------------------------------------------------------------------

    def kg_add(
        self,
        subject: str,
        predicate: str,
        object: str,
        valid_from: str = None,
        source: str = None,
        supersede: bool = False,
    ) -> None:
        """Add a fact to the knowledge graph.

        ``supersede=True`` closes other open values of the same subject and
        predicate. The default leaves them current.
        """
        self.kg.add_triple(
            subject,
            predicate,
            object,
            valid_from=valid_from,
            source=source,
            supersede=supersede,
        )

    def kg_query(self, entity: str, as_of: str = None) -> list:
        """Query the knowledge graph."""
        return self.kg.query_entity(entity, as_of=as_of)

    def kg_timeline(self, entity: str) -> list:
        """Get entity timeline."""
        return self.kg.timeline(entity)

    def kg_populate(self) -> int:
        """Populate KG from all vault notes (wikilinks, tags, folders)."""
        self.gov.require("write", "kg_populate")
        with self.gov.txn():
            return self.kg.populate_from_vault(self.vault_path)

    def sync(self) -> dict:
        """
        Full sync: rebuild KG from vault, rebuild search index, rebuild palace.

        Returns dict with counts for each system.
        """
        self.gov.require("write", "sync")
        with self.gov.txn():
            kg_count = self.kg.populate_from_vault(self.vault_path)
        palace_count = self.palace.auto_build_from_vault(self.vault_path)
        index_count = self.rebuild_index() if self._enable_semantic else 0

        result = {
            "kg_triples": kg_count,
            "palace_wings": palace_count,
            "indexed_files": index_count,
        }

        # Sync personal vault too if in dual mode
        if self.is_dual_vault:
            self.personal_gov.require("write", "sync")
            with self.personal_gov.txn():
                p_kg = self.personal_kg.populate_from_vault(self.dual_config.personal_path)
            p_palace = self.personal_palace.auto_build_from_vault(self.dual_config.personal_path)
            result["personal_kg_triples"] = p_kg
            result["personal_palace_wings"] = p_palace

        logger.info("Full sync complete: %s", result)
        return result

    # -------------------------------------------------------------------------
    # Dual-vault operations
    # -------------------------------------------------------------------------

    def write(
        self,
        content: str,
        file_path: str = None,
        tags: list[str] | None = None,
        vault: str = None,
        date: str | None = None,
        valid_from: str | None = None,
    ) -> dict:
        """
        Write content to the appropriate vault.

        In dual-vault mode, auto-classifies content unless vault is specified.
        In single-vault mode, writes to the single vault.

        Args:
            content: Note content to write, at most ``MAX_NOTE_CHARS`` characters
            file_path: Target file path (relative to vault root)
            tags: Tags for classification and frontmatter.  ``None`` keeps the
                tags an existing note has; a list, empty included, replaces them.
            vault: Force target vault: "shared" or "personal"
            date: frontmatter ``date`` as "YYYY-MM-DD" (default: today), e.g.
                when the recorded conversation happened; used by date-aware
                search (``search(..., temporal=True)``).
            valid_from: frontmatter ``valid_from`` as "YYYY-MM-DD": when the
                note's content became true, if not its date.  Citations report it.

        Content that opens with a YAML frontmatter block is merged into the
        note's frontmatter instead of being stored as a second block: its
        fields replace the same fields of an existing note, ``date`` and
        ``valid_from`` arguments replace the block's values, and the block's
        tags are combined with ``tags`` (duplicates removed, block's first).
        ``vault`` in the block is ignored; OMPA sets it.

        Returns:
            dict with {vault, path, classified_as}

        Raises ValueError if ``content`` is longer than ``MAX_NOTE_CHARS``.
        """
        if isinstance(content, str) and len(content) > self.MAX_NOTE_CHARS:
            raise ValueError(f"note content exceeds {self.MAX_NOTE_CHARS} characters")
        # The classifier reads what the caller sent, header included: a
        # credential or personal marker in the block must still route the
        # note to the personal vault (Copilot review of PR 67).
        original_content = content
        inline, content = split_inline_frontmatter(content)
        for managed in _MANAGED_FM_KEYS:
            inline.pop(managed, None)
        inline_tags = _tag_list(inline.pop("tags", None)) if "tags" in inline else None
        # An argument beats the block; the block beats what the note had.
        if date is None and "date" in inline:
            date = _fm_date(inline.pop("date"))
        inline.pop("date", None)
        if valid_from is None and "valid_from" in inline:
            valid_from = _fm_date(inline.pop("valid_from"))
        inline.pop("valid_from", None)
        tags_given = tags is not None or inline_tags is not None
        # [] clears a note's tags; None leaves them
        tags = _dedupe((inline_tags or []) + _tag_list(tags))
        for field_name, value in (("date", date), ("valid_from", valid_from)):
            if value is not None and not (
                isinstance(value, str)
                and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)
                and _valid_iso(value)
            ):
                raise ValueError(f"{field_name} must be 'YYYY-MM-DD', got {value!r}")

        # Determine target vault
        if not self.is_dual_vault:
            target = VaultTarget.SHARED
            target_vault = self.vault
        elif vault:
            target = VaultTarget(vault)
            target_vault = self.vault if target == VaultTarget.SHARED else self.personal_vault
        elif self.dual_config.isolation_mode == IsolationMode.MANUAL:
            # In manual mode, default to personal (safe default)
            target = self.dual_config.default_vault
            target_vault = self.vault if target == VaultTarget.SHARED else self.personal_vault
        else:
            # Auto-classify
            target = self.dual_config.classify_content(
                original_content, tags=tags, file_path=file_path
            )
            target_vault = self.vault if target == VaultTarget.SHARED else self.personal_vault

        # Build file path if not provided
        auto_named = not file_path
        folder = name = ""
        if not file_path:
            # Use classifier to determine folder
            classification = self.classifier.classify(content[:200])
            folder = classification.suggested_folder
            # The classifier suggests thinking/ for whatever it cannot place,
            # which is most plain statements ("Alice prefers morning
            # meetings").  That folder is scratch space: search, the graph
            # and note listings leave it out, so a note stored here without a
            # path could never be found again.  A stored note goes to brain/.
            root = target_vault.vault_path
            if is_excluded(root / folder / "note.md", root):
                folder = self.UNFILED_FOLDER
            name = self._auto_note_name(content)
            file_path = self._unused_note_path(target_vault.vault_path, folder, name, content)

        # Write the note
        from datetime import datetime

        full_path = _safe_resolve(target_vault.vault_path, file_path)
        gov = self.gov if target == VaultTarget.SHARED else self.personal_gov
        assert gov is not None  # a vault that is a write target has its governance
        # ACL + legal hold checks happen before any change (denials are logged)
        gov.require("write", "write", full_path)
        existed = full_path.exists()
        if existed:
            gov.check_hold_note(full_path, "overwrite")
        # A name OMPA chose is claimed before the note is written.  Two writers
        # whose notes open the same way both saw the name unused, and the
        # second save replaced the first note.  Creating the file exclusively
        # lets one of them have it; the other picks the next name.
        reserved = False
        while auto_named:
            if not existed:
                try:
                    full_path.parent.mkdir(parents=True, exist_ok=True)
                    os.close(os.open(full_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
                    reserved = True
                    break
                except FileExistsError:
                    pass  # taken since the name was chosen
            elif full_path.stat().st_size and (
                Note.from_file(full_path).content.strip() == content.strip()
            ):
                break  # the same note written again: reuse its file
            file_path = self._unused_note_path(target_vault.vault_path, folder, name, content)
            full_path = _safe_resolve(target_vault.vault_path, file_path)
            gov.require("write", "write", full_path)
            existed = full_path.exists()
            if existed:
                gov.check_hold_note(full_path, "overwrite")

        # Rewriting a note replaces its content, not its metadata: fields this
        # call does not set (description, status, owner, the original date...)
        # are kept.  They used to be dropped.
        frontmatter: dict[str, Any] = dict(Note.from_file(full_path).frontmatter) if existed else {}
        if date or "date" not in frontmatter:
            frontmatter["date"] = date or datetime.now().strftime("%Y-%m-%d")
        if tags_given or "tags" not in frontmatter:
            frontmatter["tags"] = tags
        frontmatter.update(inline)
        if valid_from:
            frontmatter["valid_from"] = valid_from
        frontmatter["vault"] = target.value
        note = Note(path=full_path, frontmatter=frontmatter, content=content)
        target_kg = self.kg if target == VaultTarget.SHARED else self.personal_kg
        # One audit transaction: the note write and every fact derived from it
        with gov.txn():
            try:
                note.save()
            except BaseException:
                if reserved and full_path.exists() and full_path.stat().st_size == 0:
                    full_path.unlink()  # give the name back
                raise
            # Update KG + index
            if target_kg:
                target_kg.populate_from_note(full_path, target_vault.vault_path)
            gov.log_note("note.edit" if existed else "note.write", full_path, {"tags": tags})

        # Make the note searchable now (no manual rebuild).  Only touches an index
        # that is already loaded; an index loaded later catches up via refresh().
        target_semantic = (
            self._semantic if target == VaultTarget.SHARED else self._personal_semantic
        )
        target_keyword = self.keyword if target == VaultTarget.SHARED else self.personal_keyword
        key = _index_key(target_vault.vault_path, full_path)
        if is_excluded(key, target_vault.vault_path):
            # A path the caller chose inside a folder search leaves out.  It
            # used to be indexed here and dropped again at the next check of
            # the vault, so it was found for a moment and then not.
            target_keyword = target_semantic = None
        if target_keyword is not None:
            try:
                target_keyword.update_file(key)
            except Exception as e:
                logger.debug("Keyword index update after write failed for %s: %s", full_path, e)
        if target_semantic is not None:
            try:
                target_semantic.update_file(key, save=False)
            except Exception as e:
                logger.debug("Index update after write failed for %s: %s", full_path, e)
        if target_keyword is not None:
            self._changed_behind_semantic(target_semantic, target_keyword, target_vault.vault_path)

        return {
            "vault": target.value,
            "path": str(full_path),
            "classified_as": target.value,
        }

    # An auto-generated note name has at most this many words and characters.
    AUTO_NAME_WORDS = 5
    AUTO_NAME_CHARS = 40

    @classmethod
    def _auto_note_name(cls, content: str) -> str:
        """File name (no extension) for a note written without ``file_path``.

        The note's first words, joined by hyphens, punctuation removed: at most
        ``AUTO_NAME_WORDS`` whole words and ``AUTO_NAME_CHARS`` characters, and
        never ending on a stopword.  1.3.0 cut the content at 40 characters
        first, so a name could end mid-word or on "the"
        (``Preference-smoke-test-20261211-the``, 2026-12-11 smoke test, O2).
        A name made only of stopwords keeps them; an empty one is ``note``.
        Uniqueness is handled by :meth:`_unused_note_path`.
        """
        from .keyword import STOPWORDS

        words = re.sub(r"[^\w\s]", "", content[:400]).split()
        picked: list[str] = []
        for word in words[: cls.AUTO_NAME_WORDS]:
            if picked and len("-".join([*picked, word])) > cls.AUTO_NAME_CHARS:
                break
            picked.append(word[: cls.AUTO_NAME_CHARS])
        trimmed = list(picked)
        while trimmed and trimmed[-1].lower() in STOPWORDS:
            trimmed.pop()
        return "-".join(trimmed or picked) or "note"

    @staticmethod
    def _unused_note_path(vault_root: Path, folder: str, name: str, content: str) -> str:
        """Vault-relative path for an auto-named note that will not clobber another.

        The name comes from the note's first words, so different notes that
        open the same way ("Summary of the conversation with ...") used to
        land on one file and silently replace each other.  A name already
        taken by a note with different content gets a numeric suffix.  The
        same content reuses the file, so a retried write stays idempotent.
        """
        n = 1
        while True:
            rel = f"{folder}{name}.md" if n == 1 else f"{folder}{name}-{n}.md"
            existing = vault_root / rel
            if not existing.exists():
                return rel
            if existing.stat().st_size and (
                Note.from_file(existing).content.strip() == content.strip()
            ):
                return rel
            n += 1

    def export_to_shared(
        self,
        note_path: str,
        confirm: bool = True,
        sanitize: bool = True,
    ) -> dict:
        """
        Export a note from personal vault to shared vault.

        Args:
            note_path: Path relative to personal vault root
            confirm: If True, returns preview without writing (for confirmation)
            sanitize: Strip personal markers (@private, credentials, etc.)

        Returns:
            dict with {success, source, target, sanitized, preview}
        """
        if not self.is_dual_vault:
            return {"success": False, "error": "Not in dual-vault mode"}

        # Validate paths upfront to prevent traversal
        try:
            source = _safe_resolve(self.dual_config.personal_path, note_path)
            target = _safe_resolve(self.dual_config.shared_path, note_path)
        except ValueError:
            return {"success": False, "error": f"Invalid note_path: {note_path}"}

        # The preview below returns note text, so it needs the same read
        # permission as the export itself (it used to be checked only later).
        self.personal_gov.require("read", "export_to_shared", note_path)

        if self.dual_config.isolation_mode == IsolationMode.STRICT and confirm:
            # In strict mode, first call returns preview for confirmation
            if not source.exists():
                return {"success": False, "error": f"Note not found: {note_path}"}

            note = Note.from_file(source)
            content = note.content

            if sanitize:
                content = self._sanitize_content(content)

            return {
                "success": True,
                "action": "preview",
                "source": str(source),
                "target": str(target),
                "sanitized": sanitize,
                "preview": content[:500],
            }

        # Perform the export
        if not source.exists():
            return {"success": False, "error": f"Note not found: {note_path}"}
        self.gov.require("write", "export_to_shared", note_path)
        if target.exists():
            self.gov.check_hold_note(target, "overwrite")

        note = Note.from_file(source)
        if sanitize:
            note.content = self._sanitize_content(note.content)
            note.frontmatter = self._sanitize_frontmatter(note.frontmatter)

        # Update frontmatter for shared vault
        note.frontmatter["vault"] = "shared"
        note.frontmatter.pop("@private", None)

        note.path = target
        existed = target.exists()
        with self.gov.txn():
            note.save()

            # Update shared KG
            self.kg.populate_from_note(target, self.dual_config.shared_path)
            self.gov.log_note(
                "note.edit" if existed else "note.write", target, {"exported_from": "personal"}
            )

        logger.info("Exported %s to shared vault", note_path)
        return {
            "success": True,
            "action": "exported",
            "source": str(source),
            "target": str(target),
        }

    def import_to_personal(
        self,
        note_path: str,
        link_back: bool = True,
    ) -> dict:
        """
        Import a note from shared vault to personal vault.

        Args:
            note_path: Path relative to shared vault root
            link_back: Maintain a wikilink reference to the shared original

        Returns:
            dict with {success, source, target}
        """
        if not self.is_dual_vault:
            return {"success": False, "error": "Not in dual-vault mode"}

        # Validate paths upfront to prevent traversal
        try:
            source = _safe_resolve(self.dual_config.shared_path, note_path)
            target = _safe_resolve(self.dual_config.personal_path, note_path)
        except ValueError:
            return {"success": False, "error": f"Invalid note_path: {note_path}"}

        if not source.exists():
            return {"success": False, "error": f"Note not found: {note_path}"}
        self.gov.require("read", "import_to_personal", note_path)
        self.personal_gov.require("write", "import_to_personal", note_path)
        if target.exists():
            self.personal_gov.check_hold_note(target, "overwrite")

        note = Note.from_file(source)
        note.frontmatter["vault"] = "personal"
        note.frontmatter["imported_from"] = str(source)

        if link_back:
            note.content += f"\n\n---\n*Imported from shared: [[{note_path}]]*"

        note.path = target
        existed = target.exists()
        with self.personal_gov.txn():
            note.save()

            # Update personal KG
            if self.personal_kg:
                self.personal_kg.populate_from_note(target, self.dual_config.personal_path)
            self.personal_gov.log_note(
                "note.edit" if existed else "note.write", target, {"imported_from": "shared"}
            )

        logger.info("Imported %s to personal vault", note_path)
        return {
            "success": True,
            "source": str(source),
            "target": str(target),
        }

    # -------------------------------------------------------------------------
    # Audit memory: deletion, erasure, policies, ACL, verification, as_of
    # -------------------------------------------------------------------------

    # -------------------------------------------------------------------------
    # Delete, restore and the trash (ompa/trash.py)
    # -------------------------------------------------------------------------

    def _trash(self, vault: str) -> Trash:
        return Trash(self._ctx(vault)[4], vault)

    def _palace_of(self, vault: str) -> Palace | None:
        return self.palace if vault == "shared" else self.personal_palace

    def _note_to_delete(self, file_path: str, vault: str | None) -> tuple[str, Path, str] | str:
        """``(vault, resolved path, vault-relative path)`` of one note, or why not.

        Refuses anything that is not exactly one existing note file: a glob, a
        folder, a hidden path, a file that is not .md, a symbolic link, a path
        outside the vault, a missing file.  With ``vault`` None in dual-vault
        mode, the vault that has the note is used; a note in both is refused.
        Write permission is checked on the vault before the note is looked up.
        """
        if not isinstance(file_path, str) or not file_path.strip():
            return "file_path must name one note"
        raw = file_path.strip()
        if any(c in raw for c in "*?[]"):
            return f"{raw!r} looks like a pattern; name one note (no * ? [ ])"
        if vault is not None and vault not in ("shared", "personal"):
            return f"unknown vault {vault!r}: use 'shared' or 'personal'"
        names = [vault] if vault is not None else self._govs()
        if vault == "personal" and self.personal_gov is None:
            return "no personal vault (not in dual-vault mode)"
        found: list[tuple[str, Path, str]] = []
        problem = f"Note not found: {raw}"
        for name in names:
            root = Path(self._ctx(name)[4]).resolve()
            given = Path(raw)
            if given.is_absolute():
                try:
                    rel = given.relative_to(root).as_posix()
                except ValueError:
                    try:
                        rel = given.resolve().relative_to(root).as_posix()
                    except (ValueError, OSError):
                        problem = f"{raw!r} is outside the vault"
                        continue
            else:
                rel = given.as_posix()
            why = note_path_problem(rel)
            if why is not None:
                return why
            try:
                full = _safe_resolve(root, rel)
            except ValueError:
                problem = f"{raw!r} is outside the vault"
                continue
            # where the name leads must be a note too ("a.md" -> .palace/acl.json)
            why = note_path_problem(full.relative_to(root).as_posix())
            if why is not None:
                return why
            if (root / rel).is_symlink():
                return f"{raw!r} is a symbolic link; only note files can be deleted"
            if vault is not None or full.exists():
                # Without a vault named, only a vault that has the path is
                # checked: a writer of the personal vault alone may delete there.
                self._ctx(name)[0].require("write", "delete_note", full)
            if full.is_dir():
                return f"{raw!r} is a folder; name one note"
            if full.is_file():
                found.append((name, full, full.relative_to(root).as_posix()))
        if len(found) > 1:
            return f"{raw!r} exists in both vaults; pass vault='shared' or vault='personal'"
        if not found and vault is None:
            # as before the trash: no "not found" for a principal who may not write
            self.gov.require("write", "delete_note", raw)
        return found[0] if found else problem

    def delete_note(self, file_path: str, vault: str | None = None) -> dict:
        """Move one note to the vault's trash; :meth:`restore_note` puts it back.

        The file is moved unchanged into ``<vault>/.palace/trash/<trash_id>/``
        under its vault-relative path.  It leaves the keyword and semantic
        indexes and the palace drawers, and the knowledge-graph facts derived
        from it (links, tags, folders, date) are closed (see
        :meth:`KnowledgeGraph.retract_note`); facts added with ``kg_add``
        stay.  With auditing on, the deletion is a ``note.delete`` entry with
        the trash id and the note's SHA-256.

        Needs ``write`` (an overwrite, which needs no more, already loses the
        old content for good).  Raises :class:`LegalHoldError` if a legal hold
        covers the note.  Returns ``{"success": False, "error": ...}`` for a
        path that is not one existing note (see :meth:`_note_to_delete`).

        ``vault``: "shared" or "personal" in dual-vault mode; None finds the
        vault that holds the note.  Each vault has its own trash, so a
        personal note never moves into the shared vault.
        """
        target = self._note_to_delete(file_path, vault)
        if isinstance(target, str):
            return {"success": False, "error": target}
        name, full, rel = target
        gov, kg, keyword, sem_attr, root = self._ctx(name)
        gov.check_hold_note(full, "delete")
        try:
            raw = full.read_bytes()
        except FileNotFoundError:  # deleted by another process since the check
            return {"success": False, "error": f"Note not found: {rel}"}
        sha = hashlib.sha256(raw).hexdigest()
        trash = self._trash(name)
        meta = {
            "vault": name,
            "deleted_at": utc_now(),
            "deleted_by": self.principal,
            "sha256": sha,
            "bytes": len(raw),
        }
        if kg is not None:
            # every fact recorded with this note as its source, closed below or
            # not (kg_add): retention of the trashed note deletes these rows,
            # and none added later for a new note at the same path
            meta["fact_ids"] = self._facts_sourced_from(kg, full)
        with gov.txn():
            try:
                entry = trash.put(full, rel, meta)
            except FileNotFoundError:
                # another process moved it to the trash first; put() left nothing
                return {"success": False, "error": f"Note not found: {rel}"}
            try:
                retracted = kg.retract_note(full, root) if kg is not None else 0
                gov.log_note("note.delete", full, {"trash_id": entry.id, "sha256": sha})
            except BaseException:
                move_no_clobber(entry.dir / rel, full)
                trash.purge(entry)
                raise
        key = str(full)
        palace = self._palace_of(name)
        drawers = (
            palace.unlink_drawers(lambda d: _drawer_path(trash.root, d) == key)
            if palace is not None
            else []
        )
        entry.meta.update({"drawers": drawers, "facts_retracted": retracted})
        trash.write_meta(entry)
        sem = getattr(self, sem_attr)
        purge_index_paths(keyword, sem, {key})
        if sem is not None:
            sem.save_index()
        self._changed_behind_semantic(sem, keyword, root)
        if sem is None:
            self._forget_cached_semantic(root)  # it still holds the deleted note
        return {
            "success": True,
            "vault": name,
            "path": key,
            "trash_id": entry.id,
            "facts_retracted": retracted,
        }

    # The most notes one delete_notes_by_tag call moves to the trash.  A tag on
    # more notes than this is refused whole, so a broad tag cannot empty a vault
    # in one call; delete in smaller groups or by path instead.
    DELETE_BY_TAG_MAX = 200

    def delete_notes_by_tag(self, tag: str, vault: str | None = None, dry_run: bool = True) -> dict:
        """Move every note tagged ``tag`` to the trash, or (``dry_run``) list them.

        A note matches when its frontmatter ``tags`` holds ``tag``, compared
        without case and without a leading ``#``.  Notes in folders search
        leaves out (``thinking/``, hidden folders, ``.palace``) are never
        matched.  Each match goes through :meth:`delete_note`, so the path
        rules, legal holds, permissions, trash entry, index and graph cleanup
        are the same as for one note; a note that fails is reported in
        ``failed`` and the others are still deleted.  More than
        ``DELETE_BY_TAG_MAX`` matches deletes nothing.

        ``dry_run`` (the default) changes nothing and returns the paths that
        would be deleted.
        """
        want = str(tag or "").strip().lstrip("#").strip().lower()
        if not want:
            return {"success": False, "error": "tag must name one tag"}
        if vault is not None and vault not in ("shared", "personal"):
            return {
                "success": False,
                "error": f"unknown vault {vault!r}: use 'shared' or 'personal'",
            }
        if vault == "personal" and self.personal_gov is None:
            return {"success": False, "error": "no personal vault (not in dual-vault mode)"}
        names = [vault] if vault is not None else self._govs()
        # Write permission on a vault before it is scanned, dry run included:
        # the listing reveals note paths and tags (Copilot review of PR 67).
        # A vault named explicitly raises AccessDeniedError; without one, a
        # vault the principal may not write is skipped, as delete_note does,
        # and the call raises only when no vault is left.
        allowed: list[str] = []
        denied: Exception | None = None
        for name in names:
            try:
                self._ctx(name)[0].require("write", "delete_notes_by_tag", f"tag:{want}")
            except AccessDeniedError as e:
                if vault is not None:
                    raise
                denied = e
                continue
            allowed.append(name)
        if not allowed and denied is not None:
            raise denied
        matches: list[tuple[str, Path, str]] = []
        for name in allowed:
            root = Path(self._ctx(name)[4]).resolve()
            for path, _ in walk_notes(root):
                full = Path(path)
                try:
                    rel = full.resolve().relative_to(root).as_posix()
                except (ValueError, OSError):
                    continue
                if note_path_problem(rel) is not None or full.is_symlink():
                    continue
                tags = _tag_list(Note.from_file(full).frontmatter.get("tags"))
                if any(t.lstrip("#").lower() == want for t in tags):
                    matches.append((name, full, rel))
        matches.sort(key=lambda m: (m[0], m[2]))
        result: dict[str, Any] = {
            "success": True,
            "dry_run": bool(dry_run),
            "tag": want,
            "matched": len(matches),
        }
        if len(matches) > self.DELETE_BY_TAG_MAX:
            result.update(
                success=False,
                error=(
                    f"{len(matches)} notes have this tag; one call deletes at most "
                    f"{self.DELETE_BY_TAG_MAX}. Nothing was deleted."
                ),
                paths=[m[2] for m in matches[:20]],
            )
            return result
        if dry_run:
            result["would_delete"] = [{"vault": n, "path": r} for n, _, r in matches]
            return result
        deleted: list[dict] = []
        failed: list[dict] = []
        for name, full, rel in matches:
            try:
                r = self.delete_note(str(full), vault=name)
            except Exception as e:  # a legal hold or a permission denial on one note
                failed.append({"vault": name, "path": rel, "error": str(e)})
                continue
            if r.get("success"):
                deleted.append({"vault": name, "path": rel, "trash_id": r["trash_id"]})
            else:
                failed.append({"vault": name, "path": rel, "error": r.get("error")})
        result.update(deleted=deleted, failed=failed)
        if failed and not deleted:
            result["success"] = False
        return result

    @staticmethod
    def _facts_sourced_from(kg, note: Path) -> list[str]:
        """Ids of the facts whose source is ``note`` (resolved, as retention matches them)."""
        target = str(note)
        with kg._conn() as conn:
            rows = conn.execute(
                "SELECT id, source_file FROM triples WHERE source_file IS NOT NULL"
            ).fetchall()
        return sorted(
            r["id"]
            for r in rows
            if Path(r["source_file"]).name == note.name and _resolved(r["source_file"]) == target
        )

    @staticmethod
    def _trash_fact_ids(kg, entries: list) -> list[str]:
        """The facts of trashed notes that retention deletes with them.

        Those recorded at delete time (``fact_ids`` in ``trash.json``), less a
        row a live note states now: still open, with the content hash of the
        file at its source (a new note at the same path that stated the same
        fact may have taken the row over).
        """
        wanted = {
            i
            for e in entries
            if isinstance(e.meta.get("fact_ids"), list)
            for i in e.meta["fact_ids"]
            if isinstance(i, str)
        }
        if not wanted:
            return []
        with kg._conn() as conn:
            rows = conn.execute(
                "SELECT id, valid_to, source_file, source_sha256 FROM triples"
            ).fetchall()
        out = []
        for r in rows:
            if r["id"] not in wanted:
                continue
            if r["valid_to"] is None and r["source_sha256"] and r["source_file"]:
                try:
                    live = hashlib.sha256(Path(r["source_file"]).read_bytes()).hexdigest()
                except OSError:
                    live = None
                if live == r["source_sha256"]:
                    continue
            out.append(r["id"])
        return sorted(out)

    def restore_note(self, trash_id: str, vault: str | None = None) -> dict:
        """Put a note deleted with :meth:`delete_note` back where it was.

        The file returns byte for byte (and with its modification time) to
        its vault-relative path, is indexed again, its facts are derived again
        and it is linked into the palace drawers it was removed from.  With
        auditing on this is a ``note.restore`` entry.  Refused, changing
        nothing, when a file or folder now exists at that path.  Needs
        ``write``.
        """
        if not isinstance(trash_id, str) or not TRASH_ID.match(trash_id):
            return {"success": False, "error": f"{trash_id!r} is not a trash id (t-xxxxxxxx)"}
        if vault is not None and vault not in ("shared", "personal"):
            return {"success": False, "error": f"unknown vault {vault!r}"}
        names = [vault] if vault is not None else self._govs()
        found = [(n, e) for n in self._govs(names) if (e := self._trash(n).get(trash_id))]
        if not found:
            # as delete_note: no "not found" for a principal who may write in no vault searched
            govs = [self._ctx(n)[0] for n in self._govs(names)]
            if govs and not any(g.acl is None or g.acl.allows(g.principal, "write") for g in govs):
                govs[0].require("write", "restore_note", trash_id)
            return {"success": False, "error": f"No trash entry {trash_id}"}
        name, entry = found[0]
        gov, kg, keyword, sem_attr, root = self._ctx(name)
        gov.require("write", "restore_note", entry.rel or trash_id)
        if entry.note is None or entry.rel is None:
            return {"success": False, "error": f"Trash entry {trash_id} holds no note"}
        why = note_path_problem(entry.rel)
        if why is not None:
            return {"success": False, "error": why}
        vault_root = Path(root).resolve()
        try:
            dest = _safe_resolve(vault_root, entry.rel)
        except ValueError:
            return {"success": False, "error": f"{entry.rel!r} is outside the vault"}
        # where the path leads now must be a note too (a folder may have become
        # a link to .palace), as delete_note checks
        why = note_path_problem(dest.relative_to(vault_root).as_posix())
        if why is not None:
            return {"success": False, "error": why}
        # _safe_resolve followed a link at the path itself; a dangling one
        # still occupies it
        here = vault_root / entry.rel
        if dest.exists() or dest.is_symlink() or here.exists() or here.is_symlink():
            return {
                "success": False,
                "error": f"{entry.rel} exists again; move or delete it before restoring {trash_id}",
            }
        trash = self._trash(name)
        meta = entry.meta
        with gov.txn():
            try:
                trash.take(entry, dest)
            except FileNotFoundError:
                # another process restored or emptied it first
                return {"success": False, "error": f"No trash entry {trash_id}"}
            except FileExistsError:
                return {
                    "success": False,
                    "error": f"{entry.rel} exists again; move or delete it before restoring {trash_id}",
                }
            gov.log_note("note.restore", dest, {"trash_id": trash_id})
            facts = kg.populate_from_note(dest, vault_root) if kg is not None else 0
        palace = self._palace_of(name)
        drawers = meta.get("drawers")
        if palace is not None and isinstance(drawers, list):
            for pair in drawers:
                if (
                    isinstance(pair, list)
                    and len(pair) == 2
                    and all(isinstance(x, str) for x in pair)
                ):
                    palace.link_drawer(pair[0], pair[1], str(dest))
        if not is_excluded(dest, vault_root):
            self._auto_update_index(dest, keyword, getattr(self, sem_attr), root)
        return {
            "success": True,
            "vault": name,
            "trash_id": trash_id,
            "path": str(dest),
            "facts_derived": facts,
        }

    def list_trash(self, vault: str | None = None) -> list[dict]:
        """Deleted notes that :meth:`restore_note` can bring back, newest first.

        Each: ``trash_id``, ``vault``, ``path`` (where it is restored to),
        ``deleted_at``, ``deleted_by`` and ``bytes``.  Needs ``read``.
        """
        out: list[dict] = []
        for name in self._govs([vault] if vault else None):
            self._ctx(name)[0].require("read", "trash.list")
            out.extend(e.to_dict() for e in self._trash(name).entries())
        return sorted(out, key=lambda d: str(d.get("deleted_at") or ""), reverse=True)

    def _trash_held(self, gov: VaultGovernance, entry) -> dict | None:
        """The legal hold covering a trashed note (by its path, tags or text), if any."""
        if not gov.policies.holds or entry.note is None:
            return None
        text = entry.note.read_text(encoding="utf-8", errors="replace")
        return gov.policies.hold_for(entry.rel, _note_tags(text), text)

    def empty_trash(
        self,
        trash_ids: list[str] | None = None,
        vault: str | None = None,
        dry_run: bool = False,
    ) -> list[dict]:
        """Delete trashed notes for good: all of them, or those in ``trash_ids``.

        Needs ``admin`` (it cannot be undone).  A note a legal hold covers is
        kept: named in ``trash_ids`` it raises :class:`LegalHoldError` before
        anything is removed; when emptying everything it is skipped and listed
        under ``held_skipped``.  Logged as ``trash.purge``.  Returns one receipt
        per vault: ``purged`` (or, with ``dry_run``, ``would_purge``) trash ids,
        ``held_skipped`` and ``not_found`` ids, and ``facts_deleted``: the
        knowledge-graph facts the purged notes had (links, tags, folders, date
        and ``kg_add`` facts sourced from them), deleted with them as a live
        note's are when it is deleted for good.
        """
        wanted = None if trash_ids is None else list(trash_ids)
        # Every vault is checked (permission, holds) before anything is removed.
        plans = []
        for name in self._govs([vault] if vault else None):
            gov = self._ctx(name)[0]
            gov.require("admin", "trash.empty")
            trash = self._trash(name)
            entries = trash.entries()
            if wanted is not None:
                entries = [e for e in entries if e.id in wanted]
            held, chosen = [], []
            for e in entries:
                hold = self._trash_held(gov, e)
                if hold is None:
                    chosen.append(e)
                    continue
                held.append(e.id)
                if wanted is not None:
                    gov.log_durable(
                        "hold.blocked", {"op": "trash.empty", "hold": hold["id"], "trash_id": e.id}
                    )
                    raise LegalHoldError(
                        f"trash entry {e.id} ({e.rel}) is under legal hold {hold['id']}"
                    )
            plans.append((name, gov, trash, chosen, held))
        out = []
        for name, gov, trash, chosen, held in plans:
            receipt: dict[str, Any] = {"vault": name, "held_skipped": held}
            if dry_run:
                kg = self._ctx(name)[1]
                n = len(self._trash_fact_ids(kg, chosen)) if kg is not None else 0
                receipt.update(
                    {"dry_run": True, "would_purge": [e.id for e in chosen], "facts_deleted": n}
                )
            else:
                ids, n = self._purge_trash_and_facts(name, gov, trash, chosen, "emptied")
                receipt.update({"purged": ids, "facts_deleted": n})
            out.append(receipt)
        if wanted is not None:
            seen = {i for r in out for i in r.get("purged", r.get("would_purge", []))}
            seen |= {i for r in out for i in r["held_skipped"]}
            for r in out:
                r["not_found"] = [i for i in wanted if i not in seen]
        return out

    @staticmethod
    def _purge_trash(gov: VaultGovernance, trash: Trash, entries: list, why: dict) -> list[str]:
        purged: list[str] = []
        if not entries:
            return purged
        with gov.txn():
            for e in entries:
                trash.purge(e)
                purged.append(e.id)
            gov.log(
                "trash.purge",
                {
                    "vault": gov.name,
                    "ids": purged,
                    "paths": [e.rel for e in entries],
                    **why,
                },
            )
        return purged

    def forget(
        self, subject: str, vaults: list[str] | None = None, dry_run: bool = False
    ) -> list[dict]:
        """Right to erasure: remove every trace of ``subject`` from the vault(s).

        Deletes notes named ``subject``; redacts whole-word, case-insensitive
        mentions in other notes, palace metadata and session logs; renames
        paths containing it; deletes matching KG facts/entities; drops the
        affected search-index entries; redacts matching audit-entry bodies
        while keeping their hashes, and appends a ``forget`` tombstone (proof
        of deletion without the data); then VACUUMs every SQLite file.
        Requires ``admin``; blocked by a covering legal hold.

        Returns one receipt per vault.  ``nonce`` in a receipt is stored
        nowhere else: ``sha256(nonce + "\\0" + subject.casefold())`` equals
        the tombstone's ``subject_commitment``.

        Receipt counts (a dry run reports the same numbers the real run would,
        and changes nothing):

        - ``delete``: notes named after the subject, deleted.
        - ``redact``: notes kept at their path whose text is redacted.
        - ``rename``: notes whose path holds the subject, moved to a redacted
          path (their text is redacted too).  ``delete``, ``redact`` and
          ``rename`` never count the same note twice.
        - ``text_redacted``: every note whose text has the subject replaced,
          kept in place or renamed (``redact`` plus those renamed notes).
        - ``scrub``: other text files redacted (``palace.json``, session logs).
        - ``facts_deleted``, ``entities_deleted``: knowledge-graph rows deleted.
        - ``redacted_entries`` (with the audit log on): audit entries whose
          bodies are removed.
        - ``protected_matches``: OMPA files that mention the subject but are
          never rewritten (``acl.json``, ``policies.json``, the head file).
        - ``dry_run``: whether the call was a dry run.

        Only a real run has ``tombstone_seq``, ``tombstone_hash``,
        ``subject_commitment`` and ``nonce``.  Facts re-derived from rewritten
        notes afterwards are not counted.
        """
        out = []
        for name in self._govs(vaults):
            gov, kg, keyword, sem_attr, root = self._ctx(name)
            in_trash = self._trash_forget_plan(gov, name, subject)
            out.append(forget_vault(self, gov, kg, keyword, sem_attr, subject, dry_run))
            self._trash_forget(gov, name, in_trash, out[-1], dry_run)
            if not dry_run:
                # forget_vault rewrote palace.json; the copy in memory still
                # has the subject and would write it back on its next save
                # (restore_note links drawers)
                palace = self._palace_of(name)
                if palace is not None:
                    palace._data = palace._load()
                # An index kept from an earlier call still holds the erased
                # excerpts in memory.  It would be reloaded before its next
                # use anyway; drop it now so nothing holds them.
                self._forget_cached_semantic(root)
        return out

    def apply_retention(
        self, vaults: list[str] | None = None, dry_run: bool = False, now=None
    ) -> list[dict]:
        """Delete notes/facts older than their retention rule (skipping legal holds)."""
        out = []
        for name in self._govs(vaults):
            gov, kg, keyword, sem_attr, root = self._ctx(name)
            out.append(apply_retention_vault(self, gov, kg, keyword, sem_attr, now, dry_run))
            out[-1]["trash"] = self._trash_retention(gov, name, now, dry_run)
            if not dry_run:
                self._forget_cached_semantic(root)
        return out

    def _trash_forget_plan(self, gov: VaultGovernance, name: str, subject) -> dict:
        """What :meth:`forget` does to the trash of one vault; raises if a hold covers it.

        Runs before ``forget_vault`` changes anything.  forget() rewrites the
        text of every file in the vault, ``.palace/trash/`` included, so a
        trashed note's text and its ``trash.json`` are redacted there.  What
        is left is the path a trashed note goes back to: a note named after
        the subject is erased with its entry, and a path that names it is
        renamed the way forget() renames a live note.  A trashed note a legal
        hold covers blocks the erasure, as a live one does.
        """
        gov.require("admin", "forget")
        rx = subject_regex(subject)
        plan: dict[str, list] = {"delete": [], "rename": [], "redact": []}
        for e in self._trash(name).entries():
            if e.note is None or e.rel is None:
                continue
            text = e.note.read_text(encoding="utf-8", errors="replace")
            if not (_path_hit(rx, e.rel) or rx.search(text)):
                continue
            hold = self._trash_held(gov, e)
            if hold is not None:
                gov.log_durable(
                    "hold.blocked", {"op": "forget", "hold": hold["id"], "trash_id": e.id}
                )
                raise LegalHoldError(f"erasure blocked by legal hold {hold['id']} (in the trash)")
            if rx.fullmatch(Path(e.rel).stem):
                plan["delete"].append(e)
            elif _path_hit(rx, e.rel):
                plan["rename"].append((e, _redact_path(e.rel, rx)))
            else:
                plan["redact"].append(e)
        return plan

    def _trash_forget(
        self, gov: VaultGovernance, name: str, plan: dict, receipt: dict, dry_run: bool
    ) -> None:
        """Carry out :meth:`_trash_forget_plan` after ``forget_vault``; adds ``receipt["trash"]``."""
        counts = {"deleted": len(plan["delete"]), "renamed": len(plan["rename"])}
        counts["redacted"] = counts["renamed"] + len(plan["redact"])
        receipt["trash"] = counts
        if dry_run or not (plan["delete"] or plan["rename"] or plan["redact"]):
            return
        trash = self._trash(name)
        with gov.txn():
            for e in plan["delete"]:
                trash.purge(e)
            for e, new_rel in plan["rename"]:
                trash.rename(e, new_rel)
            for e in [e for e, _ in plan["rename"]] + plan["redact"]:
                # forget_vault has scrubbed trash.json on disk since e.meta was
                # read: start from that, or the forgotten values come back
                fresh = trash.get(e.id)
                if fresh is not None:
                    e.meta = fresh.meta
                # the hash and size of the text before redaction: not kept
                for field in ("sha256", "bytes"):
                    e.meta.pop(field, None)
                trash.write_meta(e)
            gov.log(
                "trash.forget",
                {
                    "vault": name,
                    "subject_commitment": receipt.get("subject_commitment"),
                    "entries_deleted": counts["deleted"],
                    "entries_renamed": counts["renamed"],
                },
            )

    def _trash_retention(self, gov: VaultGovernance, name: str, now, dry_run: bool) -> dict:
        """Apply the vault's retention rules to its trash (after ``apply_retention_vault``).

        A trashed note is aged like a live one, by its file's modification
        time (a move to the trash keeps it), and matched by the path and tags
        it had.  A legal hold keeps it.  Without this, deleting a note would
        keep it past the retention rule that would have expired it.
        """
        from datetime import datetime, timedelta, timezone

        now = now or datetime.now(timezone.utc)
        expired, held = [], []
        rules = [r for r in gov.policies.retention if "predicate" not in r["scope"]]
        trash = self._trash(name)
        for e in trash.entries() if rules else []:
            if e.note is None or e.rel is None:
                continue
            text = e.note.read_text(encoding="utf-8", errors="replace")
            tags = [t.lower() for t in _note_tags(text)]
            written = datetime.fromtimestamp(e.note.stat().st_mtime, timezone.utc)
            for rule in rules:
                scope = rule["scope"]
                if "tag" in scope and scope["tag"].lower() not in tags:
                    continue
                if "folder" in scope and not e.rel.startswith(scope["folder"].rstrip("/") + "/"):
                    continue
                if written >= now - timedelta(days=float(rule["ttl_days"])):
                    continue
                if self._trash_held(gov, e) is not None:
                    held.append(e.id)
                else:
                    expired.append(e)
                break
        if dry_run:
            return {"would_purge": [e.id for e in expired], "held_skipped": held}
        ids, n_facts = self._purge_trash_and_facts(name, gov, trash, expired, "retention")
        return {"purged": ids, "held_skipped": held, "facts_deleted": n_facts}

    def _purge_trash_and_facts(
        self, name: str, gov: VaultGovernance, trash: Trash, entries: list, reason: str
    ) -> tuple[list[str], int]:
        """Remove trash entries for good, with the facts their notes had.

        As deleting a live note for good (retention, or ``delete_note`` before
        the trash) deletes the facts sourced from it, so does emptying the
        trash or expiring a trashed note: the facts it had when deleted (see
        :meth:`_trash_fact_ids`).  Returns the purged ids and the facts deleted.
        """
        kg = self._ctx(name)[1]
        fact_ids = self._trash_fact_ids(kg, entries) if kg is not None else []
        why = {"reason": reason, "facts_deleted": len(fact_ids)}
        ids = self._purge_trash(gov, trash, entries, why)
        n_facts = 0
        if ids and fact_ids and kg is not None:
            n_facts = kg.delete_ids(fact_ids)
            kg.compact()
        return ids, n_facts

    def _policy_change(self, gov: VaultGovernance, op: str, item: dict) -> None:
        gov.require("admin", op)
        gov.policies.save()
        gov.log("policy.change", {"op": op, "item": item})

    def add_retention_rule(self, ttl_days: float, vault: str = "shared", **scope) -> dict:
        """Add a retention rule: ``tag=``, ``folder=``, ``predicate=`` or ``all=True``."""
        gov = self._ctx(vault)[0]
        gov.require("admin", "retention.add")
        rule = gov.policies.add_retention(ttl_days, **scope)
        self._policy_change(gov, "retention.add", rule)
        return rule

    def add_legal_hold(
        self, value: str, kind: str = "subject", reason: str = "", vault: str = "shared"
    ) -> dict:
        """Place a legal hold (``kind`` = subject | path | tag); blocks deletion."""
        gov = self._ctx(vault)[0]
        gov.require("admin", "hold.add")
        hold = gov.policies.add_hold(kind, value, reason)
        self._policy_change(gov, "hold.add", hold)
        return hold

    def remove_policy(self, policy_id: str, vault: str = "shared") -> dict | None:
        """Remove a retention rule or release a legal hold by id."""
        gov = self._ctx(vault)[0]
        gov.require("admin", "policy.remove")
        item = gov.policies.remove(policy_id)
        if item is not None:
            self._policy_change(gov, "policy.remove", item)
        return item

    def policies(self, vault: str = "shared") -> dict:
        gov = self._ctx(vault)[0]
        gov.require("read", "policies")
        return gov.policies.data

    def set_acl(self, acl: dict, vault: str = "shared") -> dict:
        """Install/replace a vault's ACL (``admin`` required once one exists)."""
        gov, kg, *_ = self._ctx(vault)
        gov.require("admin", "acl.set")
        policy = AccessPolicy(acl, gov.palace / "acl.json")
        if gov.audit is None:  # ACL implies audit (denials must be recorded)
            gov.audit = VaultGovernance(
                gov.vault_path, gov.principal, True, self._signer, gov.name
            ).audit
            gov.baseline(kg)
        policy.save()
        gov.acl = policy
        gov.log("acl.change", {"acl": acl})
        self._wire_kg(kg, gov)
        return acl

    def enable_audit(self, vault: str = "shared", baseline: bool = True) -> dict:
        """Turn on the audit chain for an existing vault (migration).  Idempotent."""
        gov, kg, *_ = self._ctx(vault)
        gov.require("admin", "audit.enable")
        if gov.audit is not None:
            return {"enabled": True, "created": False, "entries": len(gov.audit)}
        gov.audit = VaultGovernance(
            gov.vault_path, gov.principal, True, self._signer, gov.name
        ).audit
        self._wire_kg(kg, gov)
        counts = gov.baseline(kg) if baseline else {}
        return {"enabled": True, "created": True, "baseline": counts, "head": gov.audit.head()}

    def audit_verify(
        self, vaults: list[str] | None = None, verifier=None, anchors=None, drift: bool = True
    ) -> dict:
        """Verify each vault's audit chain (+ note drift); ``{"ok": bool, vault: report}``."""
        out: dict = {"ok": True}
        for name in self._govs(vaults):
            gov = self._ctx(name)[0]
            gov.require("read", "audit.verify")
            if gov.audit is None:
                out[name] = {"enabled": False}
                continue
            rep = gov.audit.verify(verifier=verifier, anchors=anchors).to_dict()
            if drift:
                rep["drift"] = gov.drift()
            out[name] = rep
            out["ok"] = out["ok"] and rep["ok"]
        return out

    def audit_head(self, vault: str = "shared") -> dict:
        """Latest chain head -- store it outside the vault to anchor the log."""
        gov = self._ctx(vault)[0]
        gov.require("read", "audit.head")
        return gov.audit.head() if gov.audit is not None else {}

    def audit_export(
        self, vault: str = "shared", start: int = 1, end: int | None = None, proofs_for=None
    ) -> dict:
        """Evidence bundle (JSON-serialisable) for entries ``start..end``."""
        gov = self._ctx(vault)[0]
        gov.require("read", "audit.export")
        if gov.audit is None:
            raise RuntimeError("audit is not enabled for this vault")
        bundle = gov.audit.export_bundle(start, end, proofs_for)
        gov.log("audit.export", {"start": start, "end": end, "entries": len(bundle["entries"])})
        return bundle

    def as_of(self, t, vault: str = "shared") -> PointInTimeView:
        """What did the agent know at transaction time ``t``?  (replays the chain)"""
        gov = self._ctx(vault)[0]
        gov.require("read", "as_of")
        if gov.audit is None:
            raise RuntimeError("as_of() needs the audit log (Ompa(audit=True))")
        return PointInTimeView(gov.audit, t)

    # Names that mark a key/value pair as a credential ("aws_secret_access_key = ...").
    _SECRET_NAME = r"[\w.\-]*(?:token|passw(?:or)?d|secret|api[_\-]?key|access[_\-]?key|private[_\-]?key)[\w.\-]*"
    _SECRET_PATTERNS = [
        # PEM private keys, whole block
        (
            re.compile(
                r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.S
            ),
            "[REDACTED]",
        ),
        # Provider key formats: OpenAI / Anthropic (sk-, sk-proj-, sk-ant-...), GitHub,
        # Slack, AWS key ids, Google API keys
        (re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"), "[REDACTED]"),
        (
            re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{22,})"),
            "[REDACTED]",
        ),
        (re.compile(r"\bxox[abeoprs]-[A-Za-z0-9\-]{10,}"), "[REDACTED]"),
        (re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), "[REDACTED]"),
        (re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"), "[REDACTED]"),
        # JSON Web Tokens and bearer credentials
        (
            re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
            "[REDACTED]",
        ),
        (re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=\-]{16,}"), r"\1 [REDACTED]"),
        # name: value / name = value
        (re.compile(rf"(?i)({_SECRET_NAME})\s*[:=]\s*\S+"), r"\1: [REDACTED]"),
    ]

    def _sanitize_content(self, content: str) -> str:
        """Remove personal markers and redact credential-shaped text.

        Best effort: it recognises common key formats and ``name: value``
        pairs whose name says "token", "password", "secret" or "key".  It is
        not a substitute for reading a note before sharing it.
        """
        content = re.sub(r"@private\b", "", content)
        content = re.sub(r"#personal\b", "", content)
        for pattern, replacement in self._SECRET_PATTERNS:
            content = pattern.sub(replacement, content)
        return content

    def _sanitize_frontmatter(self, value: Any, key: str = "") -> Any:
        """Apply the same redaction to frontmatter, which is exported with the note."""
        if key and value is not None and re.fullmatch(self._SECRET_NAME, key, re.I):
            # Whatever YAML made of it: "password: 123456" is an integer, and
            # only strings used to be redacted.
            return "[REDACTED]"
        if isinstance(value, dict):
            return {k: self._sanitize_frontmatter(v, str(k)) for k, v in value.items()}
        if isinstance(value, list):
            return [self._sanitize_frontmatter(v, key) for v in value]
        if isinstance(value, str):
            return self._sanitize_content(value)
        return value

    def migrate_to_dual_vault(
        self,
        shared_path: str | Path,
        personal_path: str | Path,
        classification_rules: str = "auto",
    ) -> dict:
        """
        Migrate a single-vault OMPA to dual-vault architecture.

        Args:
            shared_path: Path for the shared vault
            personal_path: Path for the personal vault
            classification_rules: "auto" to auto-classify, "all-shared" to keep all in shared

        Returns:
            dict with migration stats
        """
        self._refuse_if_read_only("migrate_to_dual_vault")
        shared_path = Path(shared_path).expanduser()
        personal_path = Path(personal_path).expanduser()

        shared_path.mkdir(parents=True, exist_ok=True)
        personal_path.mkdir(parents=True, exist_ok=True)

        shared_count = 0
        personal_count = 0

        notes = self.vault.list_notes()
        for note in notes:
            if classification_rules == "auto":
                target = self.dual_config.classify_content(
                    note.content,
                    tags=[str(t) for t in (note.frontmatter.get("tags") or [])],  # type: ignore[attr-defined]
                    file_path=str(note.path),
                )
            else:
                target = VaultTarget.SHARED

            try:
                rel_path = note.path.relative_to(self.vault_path)
            except ValueError:
                continue

            if target == VaultTarget.PERSONAL:
                dest = personal_path / rel_path
                personal_count += 1
            else:
                dest = shared_path / rel_path
                shared_count += 1

            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(note.path, dest)

        # Save config
        self.dual_config.shared_path = shared_path
        self.dual_config.personal_path = personal_path
        config_path = Path("~/.ompa/config.yaml").expanduser()
        self.dual_config.to_yaml(config_path)

        return {
            "shared_notes": shared_count,
            "personal_notes": personal_count,
            "config_saved": str(config_path),
        }
