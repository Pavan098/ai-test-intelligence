# User story: Cancel a booking

**As a** signed-in traveller
**I want to** cancel a booking I made
**So that** I'm not charged for a trip I no longer need

## Acceptance criteria

1. Cancelling an existing booking returns it with status `CANCELLED`.
2. A cancelled booking still appears when fetched by its ID, with status `CANCELLED`.
3. A user cannot cancel a booking ID that doesn't exist (404).
4. Cancelling requires authentication (401 without a token).
