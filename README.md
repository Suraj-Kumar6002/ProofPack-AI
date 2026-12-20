# ProofPack AI – Evidence Extraction Update

## What changed
- Course/syllabus/subject/semester PDFs are classified as `course_material` rather than `marksheet` based on generic words such as "marks" or "student".
- Course material is excluded from eligibility-rule matching and from the selected evidence pack.
- Enrollment is now tri-state: `True` only for explicit positive enrollment wording, `False` only for explicit negative wording, and `None` when the document does not establish status. This avoids incorrectly showing `Observed value False` for unrelated PDFs.
- Extraction recognizes additional English and Hindi labels for marks, attendance, income and enrollment.
- Attendance can be calculated from present days / total working days.
- Percentage can be calculated from obtained marks / maximum marks when both are clearly labeled.
- Scanned PDFs fall back to OCR using PyMuPDF + Tesseract. English and Hindi language packs are listed in `apt.txt` for Render's native Python build.
- Upload status explains when a file is course material or when no readable text was extracted.

## Render deployment
1. Replace the corresponding project files with the contents of this folder (keep your existing project structure and any other files not included here).
2. Ensure `apt.txt` is at the repository root.
3. Commit and push to GitHub; Render should redeploy from the connected branch.
4. Check the Render build log for installation of `tesseract-ocr`, `tesseract-ocr-hin`, `tesseract-ocr-eng`, and `PyMuPDF`.
5. Test with actual sample documents: a marksheet, attendance certificate, income certificate, and enrollment/bonafide certificate. A course/syllabus PDF should correctly remain `course_material` and should not satisfy any eligibility rule.

## Important limitations
- OCR is best-effort. Poor scans, handwritten text, tables, stamps and low-resolution images may need manual review.
- CGPA/SGPA is intentionally not converted to percentage because conversion depends on the issuing university's official formula.
- The application does not authenticate certificates or make official eligibility decisions. Always verify extracted values against originals.
- This update does not change your login/session cleanup architecture or database deployment strategy.
