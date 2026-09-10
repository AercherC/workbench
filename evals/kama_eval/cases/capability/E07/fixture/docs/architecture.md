# Architecture Overview

## Session lifecycle

Sessions expire after 3600 seconds (1 hour) of inactivity.
After expiry the user is redirected to the login page.

> Note: the number above is a high-level description. Refer to the code
> under `src/session/` for the values the running system actually uses.
