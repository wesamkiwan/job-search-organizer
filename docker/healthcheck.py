"""Docker runs this every minute: does the app answer? (Exit code 0 = healthy.)"""

import os
import urllib.request

# The app only answers to its own address and over HTTPS, so the request says so.
request = urllib.request.Request(
    "http://127.0.0.1:8000/accounts/login/",
    headers={
        "Host": os.environ["DJANGO_ALLOWED_HOSTS"].split(",")[0].strip(),
        "X-Forwarded-Proto": "https",
    },
)
urllib.request.urlopen(request, timeout=8)  # noqa: S310 (raises an error for 4xx and 5xx)
