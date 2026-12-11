| run | model | server | passed | right tool first | prompt tokens for the tool list | failures |
|---|---|---|---|---|---|---|
| A-documented | qwen2.5-1.5b | locus | 4/24 | 10/24 | 2201 | no tool call 7, path argument 6, wrong tool 5, tool call printed as text 2 |
| A-documented | qwen2.5-1.5b | ompa | 6/24 | 19/24 | 1754 | path argument 13, no tool call 3, wrong tool 2 |
| A-documented | qwen2.5-3b | locus | 7/24 | 20/24 | 2201 | path argument 13, wrong tool 2, no tool call 2 |
| A-documented | qwen2.5-3b | ompa | 11/24 | 22/24 | 1754 | path argument 10, wrong tool 2, bad arguments 1 |
| A-documented | llama3.2-3b | locus | 8/24 | 16/24 | 2654 | path argument 9, wrong tool 5, malformed tool call rejected by llama-server 1, second step missing 1 |
| A-documented | llama3.2-3b | ompa | 11/24 | 21/24 | 2143 | path argument 10, wrong tool 2, malformed tool call rejected by llama-server 1 |
| B-pinned | qwen2.5-3b | locus | 15/24 | 20/24 | 2201 | second step missing 3, wrong tool 2, no tool call 2, path argument 2 |
| B-pinned | qwen2.5-3b | ompa | 21/24 | 22/24 | 1754 | wrong tool 2, bad arguments 1 |
| B-pinned | qwen2.5-7b | locus | 7/8 | 8/8 | 2199 | second step missing 1 |
| B-pinned | qwen2.5-7b | ompa | 7/8 | 7/8 | 1752 | wrong tool 1 |
| B-pinned | qwen2.5-1.5b | locus | 7/24 | 10/24 | 2201 | no tool call 7, wrong tool 5, tool call printed as text 2, second step missing 2, path argument 1 |
| B-pinned | qwen2.5-1.5b | ompa | 17/24 | 19/24 | 1754 | no tool call 3, wrong tool 2, bad arguments 1, path argument 1 |
| B-pinned | llama3.2-3b | locus | 15/24 | 16/24 | 2654 | wrong tool 5, second step missing 2, wrong final answer 1, malformed tool call rejected by llama-server 1 |
| B-pinned | llama3.2-3b | ompa | 18/24 | 21/24 | 2143 | wrong final answer 3, wrong tool 2, bad arguments 1 |
| P1-patched-description-only | qwen2.5-3b | locus | 11/15 | 14/15 | 2370 | path argument 3, wrong tool 1 |
| P2-patched | qwen2.5-3b | locus | 19/24 | 22/24 | 2061 | second step missing 3, no tool call 2 |
| P2-patched | qwen2.5-3b | ompa | 18/24 | 20/24 | 1634 | wrong tool 4, bad arguments 2 |
| C-both-pinned | qwen2.5-3b | locus+ompa | 12/16 | 12/16 | 3834 | wrong tool 3, no tool call 1 |
| C-both-pinned | qwen2.5-7b | locus+ompa | 12/16 | 12/16 | 3832 | wrong tool 4 |
| D-native-pinned | qwen2.5-3b | locus+ompa | 9/16 | 11/16 | 3874 | wrong tool 5, path argument 2 |
| D-native-pinned | qwen2.5-3b | locus | 6/8 | 8/8 | 2217 | path argument 1, second step missing 1 |
| D-native-pinned | qwen2.5-3b | ompa | 8/8 | 8/8 | 1778 | none |
| E-ctx4096-both-pinned | qwen2.5-3b | locus+ompa | 1/4 | 2/4 | 3833 | request larger than the context 2, wrong tool 1 |

| run | task | qwen2.5-1.5b | qwen2.5-3b | llama3.2-3b | qwen2.5-7b |
|---|---|---|---|---|---|
| A-documented | L1-status | 0/3 | 0/3 | 0/3 | - |
| A-documented | L2-index | 2/3 | 3/3 | 3/3 | - |
| A-documented | L3-retrieve | 0/3 | 1/3 | 1/3 | - |
| A-documented | L4-retrieve | 0/3 | 0/3 | 0/3 | - |
| A-documented | L5-explain | 0/3 | 0/3 | 0/3 | - |
| A-documented | L6-inspect | 0/3 | 0/3 | 0/3 | - |
| A-documented | L7-related | 2/3 | 3/3 | 3/3 | - |
| A-documented | L8-forget | 0/3 | 0/3 | 1/3 | - |
| A-documented | O1-session | 1/3 | 0/3 | 3/3 | - |
| A-documented | O2-status | 0/3 | 0/3 | 0/3 | - |
| A-documented | O3-write | 0/3 | 0/3 | 0/3 | - |
| A-documented | O4-search | 0/3 | 3/3 | 2/3 | - |
| A-documented | O5-retrieve | 0/3 | 3/3 | 0/3 | - |
| A-documented | O6-kg-add | 1/3 | 2/3 | 3/3 | - |
| A-documented | O7-kg-query | 2/3 | 2/3 | 0/3 | - |
| A-documented | O8-forget | 2/3 | 1/3 | 3/3 | - |
| B-pinned | L1-status | 0/3 | 3/3 | 2/3 | 1/1 |
| B-pinned | L2-index | 2/3 | 3/3 | 3/3 | 1/1 |
| B-pinned | L3-retrieve | 0/3 | 1/3 | 1/3 | 1/1 |
| B-pinned | L4-retrieve | 0/3 | 0/3 | 0/3 | 1/1 |
| B-pinned | L5-explain | 0/3 | 0/3 | 0/3 | 0/1 |
| B-pinned | L6-inspect | 3/3 | 2/3 | 3/3 | 1/1 |
| B-pinned | L7-related | 2/3 | 3/3 | 3/3 | 1/1 |
| B-pinned | L8-forget | 0/3 | 3/3 | 3/3 | 1/1 |
| B-pinned | O1-session | 3/3 | 3/3 | 3/3 | 1/1 |
| B-pinned | O2-status | 3/3 | 3/3 | 0/3 | 1/1 |
| B-pinned | O3-write | 0/3 | 1/3 | 0/3 | 0/1 |
| B-pinned | O4-search | 2/3 | 3/3 | 3/3 | 1/1 |
| B-pinned | O5-retrieve | 1/3 | 3/3 | 3/3 | 1/1 |
| B-pinned | O6-kg-add | 3/3 | 2/3 | 3/3 | 1/1 |
| B-pinned | O7-kg-query | 2/3 | 3/3 | 3/3 | 1/1 |
| B-pinned | O8-forget | 3/3 | 3/3 | 3/3 | 1/1 |
| P1-patched-description-only | L1-status | - | 3/3 | - | - |
| P1-patched-description-only | L2-index | - | 3/3 | - | - |
| P1-patched-description-only | L3-retrieve | - | 2/3 | - | - |
| P1-patched-description-only | L4-retrieve | - | 1/3 | - | - |
| P1-patched-description-only | L5-explain | - | 2/3 | - | - |
| P2-patched | L1-status | - | 3/3 | - | - |
| P2-patched | L2-index | - | 3/3 | - | - |
| P2-patched | L3-retrieve | - | 2/3 | - | - |
| P2-patched | L4-retrieve | - | 2/3 | - | - |
| P2-patched | L5-explain | - | 0/3 | - | - |
| P2-patched | L6-inspect | - | 3/3 | - | - |
| P2-patched | L7-related | - | 3/3 | - | - |
| P2-patched | L8-forget | - | 3/3 | - | - |
| P2-patched | O1-session | - | 3/3 | - | - |
| P2-patched | O2-status | - | 3/3 | - | - |
| P2-patched | O3-write | - | 0/3 | - | - |
| P2-patched | O4-search | - | 3/3 | - | - |
| P2-patched | O5-retrieve | - | 2/3 | - | - |
| P2-patched | O6-kg-add | - | 1/3 | - | - |
| P2-patched | O7-kg-query | - | 3/3 | - | - |
| P2-patched | O8-forget | - | 3/3 | - | - |
| C-both-pinned | L1-status | - | 1/1 | - | 1/1 |
| C-both-pinned | L2-index | - | 1/1 | - | 1/1 |
| C-both-pinned | L3-retrieve | - | 0/1 | - | 0/1 |
| C-both-pinned | L4-retrieve | - | 0/1 | - | 0/1 |
| C-both-pinned | L5-explain | - | 0/1 | - | 0/1 |
| C-both-pinned | L6-inspect | - | 1/1 | - | 1/1 |
| C-both-pinned | L7-related | - | 1/1 | - | 1/1 |
| C-both-pinned | L8-forget | - | 1/1 | - | 1/1 |
| C-both-pinned | O1-session | - | 1/1 | - | 1/1 |
| C-both-pinned | O2-status | - | 1/1 | - | 1/1 |
| C-both-pinned | O3-write | - | 0/1 | - | 0/1 |
| C-both-pinned | O4-search | - | 1/1 | - | 1/1 |
| C-both-pinned | O5-retrieve | - | 1/1 | - | 1/1 |
| C-both-pinned | O6-kg-add | - | 1/1 | - | 1/1 |
| C-both-pinned | O7-kg-query | - | 1/1 | - | 1/1 |
| C-both-pinned | O8-forget | - | 1/1 | - | 1/1 |
| D-native-pinned | L1-status | - | 0/1 | - | - |
| D-native-pinned | L2-index | - | 1/1 | - | - |
| D-native-pinned | L3-retrieve | - | 0/1 | - | - |
| D-native-pinned | L4-retrieve | - | 0/1 | - | - |
| D-native-pinned | L5-explain | - | 0/1 | - | - |
| D-native-pinned | L6-inspect | - | 0/1 | - | - |
| D-native-pinned | L7-related | - | 1/1 | - | - |
| D-native-pinned | L8-forget | - | 1/1 | - | - |
| D-native-pinned | O1-session | - | 1/1 | - | - |
| D-native-pinned | O2-status | - | 1/1 | - | - |
| D-native-pinned | O3-write | - | 0/1 | - | - |
| D-native-pinned | O4-search | - | 1/1 | - | - |
| D-native-pinned | O5-retrieve | - | 0/1 | - | - |
| D-native-pinned | O6-kg-add | - | 1/1 | - | - |
| D-native-pinned | O7-kg-query | - | 1/1 | - | - |
| D-native-pinned | O8-forget | - | 1/1 | - | - |
| D-native-pinned | L1-status | - | 0/1 | - | - |
| D-native-pinned | L2-index | - | 1/1 | - | - |
| D-native-pinned | L3-retrieve | - | 1/1 | - | - |
| D-native-pinned | L4-retrieve | - | 1/1 | - | - |
| D-native-pinned | L5-explain | - | 0/1 | - | - |
| D-native-pinned | L6-inspect | - | 1/1 | - | - |
| D-native-pinned | L7-related | - | 1/1 | - | - |
| D-native-pinned | L8-forget | - | 1/1 | - | - |
| D-native-pinned | O1-session | - | 1/1 | - | - |
| D-native-pinned | O2-status | - | 1/1 | - | - |
| D-native-pinned | O3-write | - | 1/1 | - | - |
| D-native-pinned | O4-search | - | 1/1 | - | - |
| D-native-pinned | O5-retrieve | - | 1/1 | - | - |
| D-native-pinned | O6-kg-add | - | 1/1 | - | - |
| D-native-pinned | O7-kg-query | - | 1/1 | - | - |
| D-native-pinned | O8-forget | - | 1/1 | - | - |
| E-ctx4096-both-pinned | L3-retrieve | - | 0/1 | - | - |
| E-ctx4096-both-pinned | L5-explain | - | 0/1 | - | - |
| E-ctx4096-both-pinned | O1-session | - | 1/1 | - | - |
| E-ctx4096-both-pinned | O5-retrieve | - | 0/1 | - | - |

43 ('A-documented', 'llama3.2-3b', 'store_path', '.locus')
36 ('A-documented', 'llama3.2-3b', 'vault_path', '.')
29 ('B-pinned', 'llama3.2-3b', 'store_path', '.locus')
28 ('B-pinned', 'qwen2.5-3b', 'store_path', '.locus')
24 ('A-documented', 'qwen2.5-3b', 'store_path', '.locus')
15 ('B-pinned', 'llama3.2-3b', 'vault_path', '.')
12 ('A-documented', 'qwen2.5-1.5b', 'vault_path', '.')
12 ('B-pinned', 'qwen2.5-1.5b', 'vault_path', '.')
11 ('C-both-pinned', 'qwen2.5-7b', 'vault_path', '.')
10 ('A-documented', 'qwen2.5-1.5b', 'store_path', '.locus')
10 ('A-documented', 'qwen2.5-3b', 'vault_path', '.')
10 ('B-pinned', 'qwen2.5-3b', 'vault_path', '.')
10 ('B-pinned', 'qwen2.5-1.5b', 'store_path', '.locus')
10 ('D-native-pinned', 'qwen2.5-3b', 'vault_path', '.')
9 ('P1-patched-description-only', 'qwen2.5-3b', 'store_path', '')
7 ('B-pinned', 'qwen2.5-7b', 'store_path', '.locus')
7 ('B-pinned', 'qwen2.5-7b', 'vault_path', '.')
5 ('A-documented', 'llama3.2-3b', 'vault_path', 'vault')
5 ('A-documented', 'llama3.2-3b', 'vault_path', 'your_vault_path')
5 ('D-native-pinned', 'qwen2.5-3b', 'store_path', '.locus')
4 ('A-documented', 'llama3.2-3b', 'vault_path', '/path/to/vault')
4 ('A-documented', 'llama3.2-3b', 'vault_path', './ompa_vault_path')
4 ('C-both-pinned', 'qwen2.5-3b', 'vault_path', '.')
3 ('D-native-pinned', 'qwen2.5-3b', 'store_path', '.')
3 ('E-ctx4096-both-pinned', 'qwen2.5-3b', 'vault_path', '.')
2 ('A-documented', 'qwen2.5-1.5b', 'vault_path', './')
2 ('A-documented', 'qwen2.5-3b', 'store_path', '.')
2 ('A-documented', 'llama3.2-3b', 'vault_path', '~')
2 ('A-documented', 'llama3.2-3b', 'vault_path', './')
2 ('A-documented', 'llama3.2-3b', 'vault_path', './shared/notes')
2 ('B-pinned', 'qwen2.5-3b', 'store_path', '.')
2 ('B-pinned', 'qwen2.5-1.5b', 'vault_path', './')
2 ('C-both-pinned', 'qwen2.5-7b', 'store_path', '.locus')
1 ('A-documented', 'qwen2.5-1.5b', 'store_path', '/home/claude/lm/fixture/notes')
1 ('A-documented', 'qwen2.5-1.5b', 'vault_path', 'shared')
1 ('A-documented', 'llama3.2-3b', 'vault_path', './notes')
1 ('A-documented', 'llama3.2-3b', 'vault_path', 'vault_path')
1 ('A-documented', 'llama3.2-3b', 'vault_path', 'ompa_vault_path')
1 ('A-documented', 'llama3.2-3b', 'vault_path', 'knowledge_graph')
1 ('A-documented', 'llama3.2-3b', 'vault_path', 'path/to/vault')
