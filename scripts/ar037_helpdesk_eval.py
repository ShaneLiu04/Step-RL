"""AR037: transaction layer vs unmodified django-helpdesk.  Same as ``step-rl helpdesk-eval``."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from step_rl.integrations.django_helpdesk.run import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
