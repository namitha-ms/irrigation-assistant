# Conversation transcripts

Copied word for word from the screenshots in `screenshots/` (also in Section 6 of the report).
Recorded with the real LLM (openai/gpt-oss-120b on Groq) through the Streamlit chat page.
The result label shown under a reply is given in square brackets.

Every chat starts with the same welcome message:
"Hello! I can help you book, check, move or cancel your canal water slot. Please start by telling me your farmer ID, for example: I'm F-07."

---

## T1: Make a booking (UC1)

Session `f16a74d421aa` · Setup: fresh seed data · Screenshot: `04_T1_make_booking.png`

| Turn | Speaker | Message |
|---|---|---|
| 1 | Farmer | I'm F-07. Book 4 hours for plot P-17 on Thursday from 6 am. |
| | Assistant | Yes, book plot P-17 on outlet D2-O3 for Thu 10 Dec, 06:00-10:00? |
| 2 | Farmer | Yes |
| | Assistant | Booked B-0001: plot P-17, outlet D2-O3, Thu 10 Dec, 06:00–10:00. 2 of 6 quota hours remain. SMS confirmation: SIMULATED, not sent. **[SUCCESS]** |

Result: as expected. Nothing was saved until "Yes"; one booking, 4 of 6 quota hours used.

---

## T2: Reschedule using context (UC1 then UC5)

Session `0d98265ce94f` · Setup: fresh seed data; all turns in one chat · Screenshot: `05_T2_reschedule_using_context.png`

| Turn | Speaker | Message |
|---|---|---|
| 1 | Farmer | I'm F-07. Book 4 hours for plot P-17 on Thursday from 6 am. |
| | Assistant | Yes, I'll book plot P-17 on outlet D2-O3 for Thu 10 Dec, 06:00-10:00. Confirm? |
| 2 | Farmer | Yes |
| | Assistant | Booked B-0001: plot P-17, outlet D2-O3, Thu 10 Dec, 06:00–10:00. 2 of 6 quota hours remain. SMS confirmation: SIMULATED, not sent. **[SUCCESS]** |
| 3 | Farmer | Rain is forecast on Tuesday, so move it to Friday, same time. |
| | Assistant | Sure, moving B-0001 to Fri 11 Dec, 06:00-10:00. Confirm? |
| 4 | Farmer | yes |
| | Assistant | Rescheduled B-0001: plot P-17, outlet D2-O3, Fri 11 Dec, 06:00–10:00. 2 of 6 quota hours remain. SMS confirmation: SIMULATED, not sent. |

Result: as expected. "it" was resolved to B-0001 and "same time" to 06:00 for 4 hours without asking again; the booking kept its ID.
(The label under the last reply is below the edge of the screenshot.)

---

## T3: Canal is full (UC3)

Session `2858cd2a0a98` · Setup: D2-O1 (P-30), D2-O2 (P-03) and D2-O4 (P-05) booked for Thu 10 Dec 08:00–12:00 first, so distributary D2 is at its 30-cusec capacity · Screenshot: `06_T3_canal_full.png`

| Turn | Speaker | Message |
|---|---|---|
| 1 | Farmer | I'm F-07. Book P-17 on Thursday, 8 am to 2 pm. |
| | Assistant | Sorry, that did not work: Plot P-17 cannot be booked for Thu 10 Dec, 08:00–14:00: distributary D2 is full at Thu 10 Dec 08:00 (40 of 30 cusecs needed) (R1) **[FAILED]** |

Result: the capacity rule (R1) refused the booking and nothing was saved. No alternative slots were shown, although UC3 expects them. Known defect: the reply check in `agent.py` reads "cannot be booked" as a claim that something was booked, so it replaces the LLM's reply (which lists the free slots) with a fixed template.

---

## T4: Wrong input (UC7a)

Session `cc08f54538d6` · Setup: fresh seed data · Screenshot: `07_T4_wrong_input.png`

| Turn | Speaker | Message |
|---|---|---|
| 1 | Farmer | I'm F-07. Book plot P-99 for 30 hours yesterday. |
| | Assistant | I'm sorry, but I can't book water for a past date, and plot P-99 isn't one of your registered plots. Please give a valid plot ID and a future date you'd like to book. |

Result: both problems reported in one reply; nothing saved; no crash. No result label, because no tool was called.

---

## T5: Unrelated question during a booking (UC9)

Session `b1441ba5a2d9` · Setup: fresh seed data · Screenshots: `08_T5_unrelated_question.png`, `10_database_and_audit_log.png`

| Turn | Speaker | Message |
|---|---|---|
| 1 | Farmer | I'm F-07. I need water tomorrow. |
| | Assistant | Sure! For plot P-17, what start time and how many hours would you like the water slot on Thu 10 Dec? |
| 2 | Farmer | What's the wheat price in the mandi today? |
| | Assistant | I can only help with canal water bookings. Let me know the start time and duration you need for tomorrow, and I'll check availability. |
| 3 | Farmer | P-17, 2 hours from 7 am. |
| | Assistant | Yes, I'll book plot P-17 on Thu 10 Dec, 07:00-09:00. Confirm? |

Result: as expected. The price question was declined without an invented answer, and "tomorrow" was not asked again.
The audit log for this session (`10_database_and_audit_log.png`) shows the `book_slot` call, the confirmation with SUCCESS, and booking B-0001 for Thu 10 Dec 07:00–09:00.
