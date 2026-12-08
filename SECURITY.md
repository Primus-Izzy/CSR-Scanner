# Security policy

## Supported versions

Security fixes are made for the latest release (1.1.x).

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub: open the **Security** tab of
<https://github.com/Primus-Izzy/CSR-Scanner>, choose **Report a vulnerability**, and describe the problem and how to
reproduce it. Do not open a public issue for it. You will get an answer within a few days; fixes are released as soon
as they are ready and the report is credited unless you prefer otherwise.

## Things to know when using the scanner

* The scanner opens the URLs you give it in a real browser and runs the page's JavaScript. Run it on a machine or in a
  container (see the Docker image) that holds nothing sensitive, and do not scan URLs you do not trust from a machine
  on a private network: a page can make requests to internal addresses.
* `--insecure` turns off TLS certificate checks. Use it only for hosts you control.
* The scanner does not store cookies, credentials or page content; the result file contains URLs, verdicts and
  explanations only.
* It sends a user agent that names the tool and links to this repository.
