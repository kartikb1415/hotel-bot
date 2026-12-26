# Hotel Operations Bot (`hotel_bot.py`)

An automated Python bot that manages a simulated 24-hour hotel day via a REST API—handling event polling, room assignment, housekeeping, guest messaging, repair dispatches, and mid-day operational notices.

## Features

- **Event-Driven Polling:** Continuously polls `/events` using a cursor (`after` / `next`) while throttling requests safely under the 5 requests/second API limit.
- **Smart Room Assignment:**
  - Respects room-type ranks (`single`, `double`, `family`), allowing upgrades when needed and preventing downgrades.
  - Parses booking comments and guest messages for special requirements (e.g., extra guests, bigger beds, step-free/wheelchair access, higher floors/street noise).
  - Reserves Floor 1 rooms for guests who need step-free access when possible.
  - Tracks assigned guests locally so already checked-in guests are not accidentally moved.
- **Housekeeping Automation:** Monitors checkouts and dispatches cleaners only to empty, dirty rooms (with a local `occupied_rooms` guard to avoid entering occupied rooms).
- **Guest Messaging & Repairs:** Classifies incoming messages into required topics, sends polite replies, escalates refund and safety issues (`escalate: true`) without promising refunds, and dispatches repairs for reported room problems.
- **Mid-Day Notice Handling:** Parses notice text for affected room numbers and deadlines, moves guests out of blocked rooms, prioritizes cleaning them, and keeps them blocked for an hour after the deadline.

## Tech Stack

- **Python 3**
- **`requests`** for HTTP API calls
- **Standard library (`re`, `time`, `os`)** for parsing, throttling, and environment-based API key configuration

## Setup & Usage

1. Install dependencies:
   ```bash
   pip install requests
