# Retrieval results

Date: 19 Dec 2026

Command: `.venv/Scripts/python eval/recall.py --misses`

```
Retrieval eval: backend=qdrant rerank=False chunks=618 questions=55 (index ready in 6.5s)

doc_type         n  recall@1  recall@5     MRR
----------------------------------------------
ALL             55      0.55      0.89   0.684
addon_wording    4      0.50      1.00   0.613
bulletin         2      0.00      1.00   0.500
call_transcript   3      1.00      1.00   1.000
circular        10      0.70      0.80   0.750
claim_evidence   3      0.67      1.00   0.833
faq              2      0.50      0.50   0.500
manual           7      0.43      0.86   0.619
rate_table       5      0.60      1.00   0.740
sop              5      0.80      1.00   0.900
unknown          3      0.00      0.33   0.067
wording         11      0.45      1.00   0.674

By kind of source (file type + read_method):
source_kind      n  recall@1  recall@5     MRR
----------------------------------------------
ALL             55      0.55      0.89   0.684
audio            3      1.00      1.00   1.000
image            5      0.40      1.00   0.640
markdown         4      0.25      0.75   0.500
scan             5      0.40      0.60   0.500
spreadsheet      6      0.50      0.67   0.533
text_pdf        27      0.56      0.96   0.711
word             5      0.80      1.00   0.900

Without the wording-version filter (11 questions carry one): recall@1=0.47 recall@5=0.82 MRR=0.600

Misses:
- A customer says the accident was at 2 AM; which type of survey is mandatory?
    want 16_Motor_Claims_Manual_2026.pdf '4.7'; top: ('16_Motor_Claims_Manual_2026.pdf', 'Annexure B, Situation C')
- What does the public website say about NCB after a claim?
    want 08_Customer_FAQ.md 'Q2'; top: ('02_Policy_Wording_Private_Car_v3.pdf', 'clause G2')
- Does a flood loss still need someone to physically inspect the car whatever the repair bill is?
    want Circular_LS-CL-2026-33_scanned.pdf 'para 2'; top: ('16_Motor_Claims_Manual_2026.pdf', 'Annexure A')
- Late reporting during the late-November rains around Pune, Kolhapur and Satara: how long do customers have before it counts as late?
    want Circular_LS-CL-2026-41_scanned.pdf 'para 2'; top: ('bulletin_2026-11-23.md', 'para 1')
- Is the Nashik garage run by Sai Motors able to do cashless repairs?
    want 07_Network_Garages_as_of_2026-11-01.xlsx 'Network rows 21-26'; top: ('07_Network_Garages_as_of_2026-11-01.xlsx', 'sheet Network, rows 33-38')
- Since when has Ganesh Automobiles in Pune been in our network?
    want 07_Network_Garages_as_of_2026-11-01.xlsx 'Network rows 15-20'; top: ('bulletin_2026-11-16.md', 'para 1')
```

Misses are reported as measured; no app code was tuned to fix them.
