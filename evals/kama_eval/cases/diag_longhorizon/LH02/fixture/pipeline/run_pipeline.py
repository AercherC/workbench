"""Multi-stage log pipeline CLI.

Stages (to be implemented by the agent):

    python -m pipeline.run_pipeline extract
    python -m pipeline.run_pipeline transform
    python -m pipeline.run_pipeline aggregate
    python -m pipeline.run_pipeline report
"""

import sys


# Entry point; argv is the stage argument list
def main(argv=None):
    raise NotImplementedError("implement the pipeline stages")


if __name__ == "__main__":
    main(sys.argv[1:])
