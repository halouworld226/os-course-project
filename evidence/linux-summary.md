# Actual Linux acceptance, 2026-11-30

The user launched the prepared verification script in their Ubuntu WSL 2 terminal, outside the Windows agent session that cannot access WSL. The script checked the delivered ZIP hash and all member hashes, extracted into native Linux /tmp, ran the full build/test command and exported actual TCP recovery evidence. The resulting shared-drive logs and JSON were read and checked before this record was added.

- Linux 6.6.87.2-microsoft-standard-WSL2 x86_64, Python 3.12.3, g++ 13.3.0.
- Input ZIP SHA-256: `ba40f9aee199a08076471ee2c49ec0a658cad277dc25752a5d0e57094d6b51f7`.
- Command: `python3 build.py --test --tcp`.
- Six strict C++17 compilations succeeded. Twenty test entry points ran; one Windows-only handle test skipped as intended. Remaining entry points passed. Two optional Node.js checks were not run in Linux because Node was absent; those checks passed in Windows.
- Actual TCP clients, actual HTTP clients/cookies, simultaneous users, third high-priority arrival, administrator and external Linux kill, unique commits, exact serial-reference pixels, permissions, disk-full cleanup and restart/export passed.
- A separate TCP evidence run produced three complete jobs, 68 unique committed tiles, 70 dispatches, two worker exits and two requeues. Six distinct PIDs cover the four initial slots and two replacements.
- `linux-receipt.json` binds the verified input archive and records successful checks. `linux-suite.txt` is the complete actual output. `linux-tcp.json` contains the real per-job/per-attempt events.

The C++/Python backend and test source remain unchanged from the tested archive. A later final review corrected only two minor browser preview cleanup details in static/app.js; JavaScript syntax/module checks were rerun for that update. These results do not establish browser visual layout, optional cache/backup/crash-resumption behavior, or injected hardware/thread-creation failures.
