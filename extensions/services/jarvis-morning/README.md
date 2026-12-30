# jarvis-morning

Every day at 7 AM, sends one Telegram message with today's events and any calendar conflicts in the next 7 days. It only reads the calendar. Plain code, no AI.

- **Quiet days:** no message if there's nothing today and no new conflict. A conflict on a later day is mentioned once, then again on the day itself.
- **Not counted as conflicts:** all-day events, declined invitations, back-to-back events, holiday and other subscribed calendars. Events marked "Free" in Google do count: Executor doesn't pass that on.
- **Calendar:** read through Executor's Google Calendar app. If it can't be read, you're told once until it works again.
- **Timer:** `jarvis-morning.timer` (user unit; edit `OnCalendar` to change the time). If the computer is asleep at 7, it runs on waking up.
- **Try it:** `python3 morning.py --print` shows the message without sending. Tests: `python3 test_morning.py`.
