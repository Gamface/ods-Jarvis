# jarvis-mail

Every 10 minutes from 7 AM to 10 PM, looks at new unread inbox mail and sends one Telegram message if something needs you. It only reads mail: it never replies, archives, labels or marks anything read.

- **What counts:** the `RULES` text in `mail.py` (people waiting on you, bills, security warnings, changed plans, deadlines). Unsure means no alert.
- **Fixed rule, no AI:** `Service Request` emails from one company alert when new or canceled, never when only revised (the user's choice; `service_request` in `mail.py`). The company's email domain is private: `{"service_request_domain": "..."}` in `~/ods/data/jarvis-mail/settings.json`.
- **Skipped without AI:** the Promotions, Social and Forums tabs, your own mail, login codes and password resets.
- **Who sees the mail:** the sender, subject and first 1,500 characters go to ChatGPT (`gpt-5.6-luna`, through Hermes), or to the private OpenRouter backup. The AI has no tools, and nothing goes into Jarvis's memory except the alert itself.
- **State:** `~/ods/data/jarvis-mail/state.json` holds message IDs only. Mail is marked seen after it was judged and any alert was delivered. The first run skips mail that's already there.
- **Problems:** you're told once if Google needs a new sign-in, or after about an hour of failures.
- **Try it:** `python3 mail.py --print` judges recent mail without sending. Tests: `python3 test_mail.py`. Uses `../jarvis-morning/morning.py` for sending.
