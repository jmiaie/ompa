# Publishing the OMPA browser demo

This folder is a complete Hugging Face Space: `README.md` (the Space card and its settings), `app.py` and `requirements.txt`. Nothing in the repository publishes it. Publishing is a manual step.

## What it needs

- A Hugging Face account. The free CPU tier (`cpu-basic`) is enough: no model is loaded, and search is keyword-only.
- No secrets, no tokens, no persistent storage. Sandboxes live on the Space's temporary disk and are meant to disappear.

## How visitors are kept apart

OMPA is a memory store, so a shared vault would let one visitor read what another typed. The app avoids that this way:

- Each browser session gets its own vault folder under the system temp directory. The folder name is a random id made on the server; no visitor input is ever used in a path.
- The handle to that folder lives in the visitor's own session state. No handler takes a folder name from the page.
- A sandbox is deleted at once when the visitor presses Reset, and otherwise about 30 minutes after its last use: a background sweep runs every 5 minutes and removes any sandbox idle for 30 minutes, so the wait can reach about 35 minutes. Closing the tab does not delete it sooner; Gradio drops a closed tab's state about an hour later, and the sweep gets there first. Every sandbox is removed when the app starts.
- A visitor who comes back to an expired sandbox gets a fresh one and a line saying so.
- Limits per sandbox: 20 changes (notes, facts and erasures) and 600 characters per note or query. A name to forget needs at least three letters or digits.
- At most 150 sandboxes exist at once. When that many exist, a new visitor takes the place of one that has been idle for 5 minutes or more. If none has, the new visitor sees "The demo is full right now" and no one's sandbox is removed. So a flood of visitors can lock new visitors out for a few minutes; it cannot reset someone who is using the page.
- Text a visitor typed is shown back with Markdown and HTML characters escaped, so it cannot add links, images or markup to the page.
- The buttons are not offered as API endpoints (`api_visibility="private"`). At most 32 requests wait in the queue, and two run at a time per handler.
- The page still says not to type anything private. It is a public server, and a banner is not a control.

## Steps

1. Create a Space named for example `ompa-demo`, SDK Gradio, hardware CPU basic. Create it private first if you want to look before others can.
2. Upload the three files `README.md`, `app.py` and `requirements.txt` from this folder to the root of the Space. `DEPLOY.md` is not needed there.
3. Wait for the build. The Space installs OMPA from the line in `requirements.txt`.
4. Open the Space in two different browsers. Add a note in one and search for it in the other: the second must not find it. Then walk the four tabs and compare with `docs/guides/demo.md`.
5. When it looks right, switch the Space to public and add its link to the README.

## Run it locally

```bash
cd space
pip install "gradio==6.33.0" -r requirements.txt   # or: pip install "gradio==6.33.0" -e ..  from a checkout
python app.py                                      # http://127.0.0.1:7860
pytest ../tests/test_space.py                      # the page's handlers, without a server
```

`OMPA_DEMO_DIR` moves the sandboxes to another folder. The app deletes every `sandbox-*` folder in it at startup, so point it at a folder used for nothing else.

## Updating a published Space

Upload the changed files to the Space again; it rebuilds by itself. A rebuild after a change to `app.py` alone may keep the OMPA it installed before. To make the Space install a newer OMPA, raise the release in `requirements.txt` (`ompa==<version>`) and upload it; the release must be on PyPI first, or the build fails. To show code that is not released yet, use `ompa @ git+https://github.com/jmiaie/ompa@<commit you tested>` in the Space's copy of that file only. Either way the line says which code the Space runs. To go back, restore the earlier files from the Space's own history (a Space is a git repository). A rebuild or restart removes every visitor's sandbox.

Keep a note here of where the Space lives and what it runs:

- Published at: https://huggingface.co/spaces/jmiaie/ompa-demo (public since 2026-12-12 UTC, free CPU basic hardware)
- What is live: the Space's Files tab shows its `app.py` and its `requirements.txt`. First deployed 2026-12-11 UTC.

## If the page comes up blank

A Space sets `GRADIO_SSR_MODE=true`, which makes Gradio render the page on the server. With Gradio 6.33.0 the Space then showed "Running" with an empty page (only an unstyled footer). `app.py` therefore calls `app.launch(ssr_mode=False)`. Keep that argument unless you have seen the page work on a Space with server-side rendering on.

## Raising the Gradio version

Change `sdk_version` in `README.md` and the version in the `space` job of `.github/workflows/ci.yml`, install that version locally, run `pytest tests/test_space.py`, click through the page in two browsers, then upload. The page relies on Gradio keeping `gr.State` on the server per session; check that first when a major version changes.

## Keeping it working

- `requirements.txt` pins a release (`ompa==1.3.1`, the first one with `ompa.demo`). The first deployment, on 2026-12-11, installed OMPA from the `main` branch because that release was not out yet; the Space may keep running that copy until this folder's `requirements.txt` is uploaded to it. Upload it only after the pinned release is on PyPI. `tests/test_demo.py` fails if `README.md`, `app.py` or `requirements.txt` here goes back to installing from GitHub.
- `sdk_version` in `README.md` pins Gradio (6.33.0, the version this was tested with). Raise it on purpose, not by accident.
- `python_version` is set to 3.12; Spaces default to 3.10, which OMPA also supports.
- The steps are the functions of `ompa.demo`, which `tests/test_demo.py` checks in CI. `tests/test_space.py` checks this page's handlers, including that two sessions get separate sandboxes, that visitor text is shown inert and that the sweep never removes a sandbox in use. It needs Gradio, so the main test jobs skip it and the `space` job in CI runs it.
- A free Space sleeps after a period without visitors and takes a short while to wake. Sandboxes do not survive that, by design.

## What was and was not tested

Tested on a development machine on 2026-12-11 with Gradio 6.33.0: the page starts; every handler returns the expected results; and two clients connected to the running server got separate sandboxes (a note written by one was not found by the other). On the Space on 2026-12-11: the build ran, the page loaded in a desktop browser and the sample search returned the decision note with its line and a matching audit check. On the public Space on 2026-12-12, without a sign-in: a note added on tab 1 was found by a search; tabs 2, 3 and 4 gave the results that `docs/guides/demo.md` describes; a second visit after an erasure got a fresh sandbox in which the erased name was still present; and at 500 pixels wide the page reflowed and the tabs that did not fit moved behind a button at the end of the tab row. Not tested: two visitors at the same moment on the Space itself, a real phone, behavior under many simultaneous visitors, and whether the free tier's memory and disk hold 150 sandboxes at once (each is a few small files and an SQLite database).
