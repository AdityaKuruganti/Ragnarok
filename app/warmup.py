"""Build-time warm-up: download the FastEmbed models and build the corpus and index, so cold starts are fast."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pipeline  # noqa: E402

pipeline.ensure_ready()
print("warm-up done; retrieval backend:", pipeline.backend())
