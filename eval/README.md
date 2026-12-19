# Your own tests: retrieval eval

`retrieval_gold.jsonl` holds 55 questions, each with the role asking, the file and the locator that should be found
(`q, role, expect_file, expect_locator`, plus `version` where the governing wording is known). A hit means the expected
file and locator appear in the top k chunks (k=5). Questions were written in a desk user's own words, not copied from the sources.

Questions by kind of source (file type + `read_method`): text_pdf 27, spreadsheet 6, scan 5, image 5, word 5, markdown 4, audio 3.
(scan = PDF read by vision/OCR; image = png/jpg and the PDF page whose table is an image.)

Run (prints recall@1, recall@5 and MRR overall, by doc type and by source kind, plus the no-version-filter comparison and misses):

    .venv/Scripts/python eval/recall.py --misses

Latest output: `eval/RESULTS.md`. Other flags: `--k`, `--fixture`, `--gold PATH`.
