"""Web mart intake (eura.style/make): parse a person's lines, store the submission.

parse.py   one model call -> per-line kind, stated facts, at most one question; groups
store.py   validated submission -> rows (+ photos to S3)
notify.py  founder alert when a submission lands, so the 48h clock is visible
"""
