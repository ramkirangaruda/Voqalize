# Wording review (Hindi, Tamil, Kannada)

Every Hindi, Tamil and Kannada line the co-pilot speaks was written by non-native speakers.
Before the demo and before any real driver hears it, a native speaker of each language
should check that it sounds like everyday highway talk, not a textbook.

**[wording-review.xlsx](wording-review.xlsx)** has one tab per language. Send each reviewer
only their tab (or the whole file; the "Start here" tab explains everything in about a
minute). A review takes 45 to 60 minutes.

Each tab has five parts:

| Part | What it holds | Rows |
|---|---|---|
| A | A real test conversation: the exact lines the app said, in order (greeting, small talk, trip start, a hazard report, unprompted alerts, reroutes, destination changes, the fleet desk) | about 50 |
| B | Every sentence pattern in `backend/app/copilot.py`, with `{slots}` the app fills in | about 95 |
| C | Hazard names, road names, place names and destinations; blanks where the name is still in English letters | about 130 |
| D | The words the app listens for, per command; reviewers add other ways drivers say it | about 45 |
| E | Buttons on the driver and fleet screens | about 20 |

Reviewers fill only the yellow columns: **Verdict** (OK, Small fix, Rewrite, Wrong meaning),
**Better wording** and **Notes**.

The "Found automatically" tab lists problems the generator spotted without a reviewer, such
as English names left in Latin letters inside Kannada lines and a listening word that mixes
two scripts.

## Applying the review

1. For each row with a better wording, edit the line in `backend/app/copilot.py` (the
   **Code ref** column gives the line), `places.py` for destinations, or the `CHIPS` /
   `REPORTS` lists in `frontend/static/driver.js` and `fleet.js` for buttons.
2. Keep every `{slot}` from the template. Numbers stay as words (the `num()` helper does it).
3. Run `cd backend && python -m pytest -q`. Some tests check exact words (for example
   "साढ़े तीन"), so update them if the wording changed on purpose.
4. Rebuild the sheet so the next reviewer sees the new lines:

```bash
cd backend
pip install openpyxl
python ../docs/wording-review/make_sheet.py
```

The generator runs the co-pilot in text mode with online place search turned off, so the
test conversation is the same on every run.
