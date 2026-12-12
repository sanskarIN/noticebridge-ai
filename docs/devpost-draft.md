# GenHacks 2026 — NoticeBridge AI project draft

**Working draft only; not submitted.**

**Name:** NoticeBridge AI

**Tagline:** Understand what changed. Know what to do. Verify the evidence.

**Suggested track:** AI, Agentic Systems, Cybersecurity, and Dev Tools (verify available options before submission).

**Problem:** Applicants may have to compare several PDFs to find a shortened deadline, a changed examination or correction-window date, a changed fee or vacancy count, or a correction to eligibility such as age, marks, qualification, or required experience. An unlinked summary leaves them searching through the documents again.

**Solution:** NoticeBridge compares two PDFs and puts consequential wording changes at the top of an English review queue. It extracts bounded structured changes for dates/times, INR fees, vacancy counts, eligibility percentages/ages, common printed qualifications, explicit experience durations, and instruction modality. Each finding opens the quoted passage on the actual PDF page. Ambiguous or OCR-derived values remain review-only, and the workflow exports source fingerprints, evidence locations, and review selections.

**Technical approach:** The comparison uses bounded text alignment, exact context anchors, explicit amendment wording, typed value extraction, and fail-closed provenance checks. A disposable worker parses the PDFs. The API recomputes supported structured claims from the quoted evidence before returning them. Qualification parsing never infers degree equivalence, and experience parsing never determines whether a person is eligible. Optional OCR recovers selected pages, and optional local AI proposes possible matches for manual review. The default demo runs with both options off.

**What makes it different:** Reviewers can inspect every important claim at the original page location. The downloadable report includes the source-file hashes, so a teammate can tie it back to the same inputs. The fictional showcase can also run as a static website with a recorded engine result and its exact PDFs.

**How built:** Python, FastAPI, PyMuPDF, Tesseract (optional for OCR), Pydantic, Pytest, React, TypeScript, Vite, PDF.js, Playwright. Explain which parts were AI-assisted at submission time and link the code repository.

**Demo flow (up to 3 minutes):** Open **Try a fictional notice**. Show that the stated application deadline moved six days earlier. Open the highlighted source and mark the item reviewed. Then inspect the ambiguous interview date and export the evidence report. The repository documents the static showcase build and the source-bound fixture generation.

**Code:** https://github.com/sanskarIN/noticebridge-ai

**Demo video:** Add the approved walkthrough to the Devpost draft.

**Live demo:** A manual-only GitHub Pages workflow is prepared for the fictional, read-only static showcase; deployment is not yet claimed here. The workflow does not deploy the FastAPI backend or enable live PDF uploads.

**Team:** Individual (verify eligibility and information in Devpost).

**Submission:** NOT sent. Only user may approve final entry submission.

## Current submission cutoff (rechecked 6 December 2026)

The official GenHacks overview, Rules and Schedule pages now agree: **December 26, 2026 at 5:00 PM EST** (**December 27 at 3:30 AM IST**). Earlier midnight wording is no longer present on those pages. Keep the internal **December 25** target to avoid last-minute eligibility or upload problems. Verify the live submission form before submitting, and seek explicit owner approval; this draft is not a submission.

## References

- https://genhacks-open.devpost.com/
- https://genhacks-open.devpost.com/rules
- https://genhacks-open.devpost.com/details/dates
