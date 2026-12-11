# Publishing the OMPA browser demo

This folder is a complete Hugging Face Space: `README.md` (the Space card and its settings), `app.py` and `requirements.txt`. Nothing in the repository publishes it. Publishing is a manual step.

## What it needs

- A Hugging Face account. The free CPU tier (`cpu-basic`) is enough: no model is loaded, and search is keyword-only.
- No secrets, no tokens, no persistent storage. Sandboxes live on the Space's temporary disk and are meant to disappear.

## How visitors are kept apart

OMPA is a memory store, so a shared vault would let one visitor read what another typed. The app avoids that this way:

- Each browser session gets its own vault folder under the system temp directory. The folder name is a random id made on the server; no visitor input is ever used in a path.
- The handle to that folder lives in the visitor's own session state. No handler takes a folder name from the page.
- A sandbox is deleted when its session state expires (30 minutes after last use) or the tab closes, when the visitor presses Reset, by a sweep each time a new sandbox is made, and at startup.
- Limits per sandbox: 20 additions (notes or facts) and 600 characters per note or query. At most 150 sandboxes exist at once; beyond that the oldest are removed, so under a flood of visitors someone's sandbox may reset early.
- The page still says not to type anything private. It is a public server, and a banner is not a control.

## Steps

1. Create a Space named for example `ompa-demo`, SDK Gradio, hardware CPU basic. Create it private first if you want to look before others can.
2. Upload the three files `README.md`, `app.py` and `requirements.txt` from this folder to the root of the Space. `DEPLOY.md` is not needed there.
3. Wait for the build. The Space installs OMPA from the line in `requirements.txt`.
4. Open the Space in two different browsers. Add a note in one and search for it in the other: the second must not find it. Then walk the four tabs and compare with `docs/guides/demo.md`.
5. When it looks right, switch the Space to public and add its link to the README.

## Keeping it working

- `requirements.txt` installs OMPA from the `main` branch, because `ompa.demo` is newer than release 1.3.0. A rebuild therefore picks up whatever is on `main`. After the next release, pin it: `ompa==<version>`.
- `sdk_version` in `README.md` pins Gradio (6.33.0, the version this was tested with). Raise it on purpose, not by accident.
- `python_version` is set to 3.12; Spaces default to 3.10, which OMPA also supports.
- The steps are the functions of `ompa.demo`, which `tests/test_demo.py` checks in CI. `tests/test_space.py` checks this page's handlers, including that two sessions get separate sandboxes, when Gradio is installed; it is skipped otherwise, so CI does not run it.
- A free Space sleeps after a period without visitors and takes a short while to wake. Sandboxes do not survive that, by design.

## What was and was not tested

Tested on a development machine with Gradio 6.33.0: the page starts; every handler returns the expected results; and two clients connected to the running server got separate sandboxes (a note written by one was not found by the other). Not tested: the build on Hugging Face itself, how the page looks in a browser, and behavior under many simultaneous visitors.
