"""Windows 10 and 11. The same parts as in linux/, with the same functions:

- desk.py        monitors, pointer and windows (user32; the part of kwin.py)
- video.py       live screen video, video_worker.py takes the pictures
- sendinput.py   mouse and keyboard output
- monitor.py     listen-only user input: Esc twice, pause on touch (raw input)
- names.py       names and places of buttons (UI Automation)
- apps.py, settings.py   start apps, open pages of Windows Settings
- confirm.py, doctor.py, launcher.py   the question, the setup checks, the icon

Coordinates are real pixels of the whole desktop: each process says that it
knows about display scaling (desk.aware).
"""
