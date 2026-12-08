"""Use CSR Scanner from Python.

    python examples/use_as_library.py https://example.com https://react.dev
"""

import sys

from csr_scanner import DetectorConfig, Scanner


def main(urls):
    config = DetectorConfig()
    config.max_workers = 3          # URLs analysed at the same time
    config.politeness.delay = 1.0   # seconds between requests to one host
    config.retry.max_retries = 1

    # One Scanner shares one browser between all the URLs.
    with Scanner(config) as scanner:
        for url in urls:
            result = scanner.scan(url)
            print(f"{result.url}: {result.rendering_type}")
            print(f"  frameworks: {', '.join(result.frameworks) or 'none found'}")
            for reason in result.reasons:
                print(f"  - {reason}")


if __name__ == "__main__":
    main(sys.argv[1:] or ["https://example.com"])
