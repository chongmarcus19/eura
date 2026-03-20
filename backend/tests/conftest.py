# Exclude tests/eval/ from default pytest collection.
# Eval tests make real LLM calls and should be run explicitly:
#   cd backend && pytest tests/eval/test_intent_classification.py -v
collect_ignore_glob = ["eval/*"]
