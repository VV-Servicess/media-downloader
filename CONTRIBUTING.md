# Contributing

Thanks for helping improve Media Downloader.

## Getting started

1. Fork the repository and create a branch from `main`.
2. Create a virtual environment and install the development dependencies:

   ```bat
   python -m venv .venv
   .venv\Scripts\activate
   python -m pip install -r requirements.txt
   ```

3. Run the checks before opening a pull request:

   ```bat
   python -m unittest discover -s tests -v
   python -m py_compile media_downloader.py
   ```

## Pull requests

- Keep each pull request focused on one change.
- Describe what changed and how you tested it.
- Do not add credentials, cookies, account data, or downloaded media to the repository.
- Preserve the app's policy of not bypassing DRM or access controls.

## Reporting bugs

Please use the bug-report template and include the app version, Python version,
Windows version, a reproducible URL only when you are allowed to share it, and
the exact error message.
