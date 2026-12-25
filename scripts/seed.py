import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import db, faq, store  # noqa: E402


def main() -> None:
    db.init_db()
    count = faq.load_faq()
    state = store.load_store()
    print(f"[seed] SQLite initialized: {db.overview_counts()}")
    print(f"[seed] Redis(fakeredis) FAQ loaded: {count} Q&A pairs, keys={faq.key_count()}")
    print(f"[seed] Redis state initialized: tenants={len(state.get('tenants', []))}, "
          f"merchants={sum(len(t.get('merchants', [])) for t in state.get('tenants', []))}, "
          f"approved_qualifications={len(state.get('approved_qualifications', []))}")
    print(f"[seed] FAQ examples: {faq.examples(3)}")


if __name__ == "__main__":
    main()
