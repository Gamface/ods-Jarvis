# jarvis-pay

Every Friday at 9 AM, matches one company's service requests with its payment notices and sends one Telegram message: what was paid, what was taken off, and which jobs are late. It only reads mail.

- **Jobs** come from the `Service Request for <order>` emails: the newest one for each order gives the job day (`Service Date`, not the print date at the top), and says if it was canceled.
- **Payments** come from the PDF in each payment notice. A notice counts only if its lines add up to the company's own total. One with no PDF, or that can't be read, is named in the message.
- **Late** means no payment `LATE_DAYS` (21) after the job date. Canceled jobs are left out. Requests don't show the pay, so a wrong amount is only noticed when the company pays less than it billed.
- **Work orders** of the sister company (`work_order_domain`, jobs like `900I-12`) are matched too. That company pays only after an invoice, and only the estimate if it comes more than `INVOICE_DAYS` (15) after the job. The message lists finished jobs with no invoice in the email yet (one sent in their app can't be seen), and after 21 days the ones with no payment. So far their jobs were never on a readable payment notice, so those stay listed until settled.
- **"M12345-D is settled"** told to Jarvis adds the number to `~/ods/data/hermes/pay/settled.txt` (rule in SOUL.md); those jobs are no longer listed.
- **No AI** reads these emails.
- **Private:** the company is set in `~/ods/data/jarvis-mail/settings.json` (`service_request_domain`, `work_order_domain`, `payment_subject`). Order numbers, customer names, towns and amounts are kept in `~/ods/data/jarvis-pay/ledger.json` (owner-only).
- **Problems:** Gmail's speed limit is waited out. A failed check is tried again every hour, three times at most, then you're told and the next week covers it.
- **Try it:** `python3 pay.py --print` shows the message without sending or saving. Tests: `python3 test_pay.py`. Uses `../jarvis-mail/mail.py` and `../jarvis-morning/morning.py`.
