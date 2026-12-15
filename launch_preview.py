"""Start the experimental NoticeBridge chat exclusively on IPv4 loopback."""
from argparse import ArgumentParser
import os
from pathlib import Path
import sys


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--trusted-pdf", action="store_true",
                        help="Enable only for the supplied fictional PDF fixtures.")
    parser.add_argument("--trained-pdf", action="store_true",
                        help="Enable the private trained PDF experiment.")
    parser.add_argument("--trained-overview", action="store_true",
                        help="Enable a separate private cited-overview preview.")
    parser.add_argument("--isolated-port", action="store_true",
                        help="Use private candidate port 8191 without replacing port 8190.")
    options = parser.parse_args()
    if options.isolated_port and not options.trained_pdf:
        parser.error("--isolated-port requires --trained-pdf.")
    if options.trained_overview and not options.trained_pdf:
        parser.error("--trained-overview requires --trained-pdf.")
    if options.trained_pdf and not options.trusted_pdf:
        parser.error("--trained-pdf requires --trusted-pdf.")
    os.environ["NOTICEBRIDGE_EXPERIMENTAL_TRAINED_PDF_QA"] = "1" if options.trained_pdf else "0"
    os.environ["NOTICEBRIDGE_EXPERIMENTAL_OVERVIEW"] = "1" if options.trained_overview else "0"
    port = 8191 if options.trained_overview or options.isolated_port else 8190 if options.trained_pdf else 8189
    # Override an inherited opt-in unless explicitly requested on this launch.
    os.environ["NOTICEBRIDGE_TRUSTED_PDF_PREVIEW"] = "1" if options.trusted_pdf else "0"
    root = Path(__file__).resolve().parent
    os.chdir(root / "backend")
    sys.path.insert(0, str(root / "backend"))
    existing = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = os.pathsep.join(
        [str(root / "backend")] + ([existing] if existing else [])
    )
    if options.trained_pdf:
        try:
            from noticebridge.trained_qa_predictor import predict
        except ImportError:
            parser.exit(2, "The isolated model runtime is not installed. No preview was started.\n")
        if not callable(predict):
            parser.exit(2, "The model predictor is invalid. No preview was started.\n")
    if options.trained_overview:
        try:
            from noticebridge.trained_overview_predictor import predict_overview
        except ImportError:
            parser.exit(2, "The isolated overview model is not installed. No preview was started.\n")
        if not callable(predict_overview):
            parser.exit(2, "The overview predictor is invalid. No preview was started.\n")
    try:
        import uvicorn
    except ModuleNotFoundError:
        parser.exit(2, "Install the preview dependencies first. See START-HERE.md.\n")
    print(f"Open http://127.0.0.1:{port}/experimental/document-chat", flush=True)
    uvicorn.run("noticebridge.corpus_upload_api:app", host="127.0.0.1", port=port,
                proxy_headers=False, access_log=False)


if __name__ == "__main__":
    main()
