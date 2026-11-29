# Release 3A — isolated Sandbox acceptance

This release uses the official Plaid HTTPS endpoints through Python's standard
library. It is not enabled for production and does not import to Bank Transactions.
Only a simulated connection is allowed. The production secret is not used.

## Local configuration

With the accounting virtual environment active:
1. Install the encryption dependency: python -m pip install "cryptography>=46,<49"
2. Generate a Fernet key locally:
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
3. Add the following entries to the existing local .env (do not overwrite other settings):
   PLAID_ENV=sandbox
   PLAID_CLIENT_ID=your_client_id
   PLAID_SANDBOX_SECRET=your_sandbox_secret
   PLAID_TOKEN_ENCRYPTION_KEY=your_generated_key
4. Preserve the encryption key securely with your recovery materials. Losing it
   prevents decryption of the saved Sandbox token. Never commit .env or share
   credentials, tokens or key values in screenshots or chat.
5. Run the accounting migrations and isolated tests before starting the server.

## Acceptance

Connections & Imports > Manage Plaid Sandbox. Confirm all active financial
accounts and their latest CSV dates, including excluded rows. Expected test dates
are checking Nov 25, savings Nov 16, Atmos Nov 18, Visa Nov 24 (2026); verify
against the actual local database rather than hardcoding dates.

Create a simulated test connection, or use Sandbox Link with test credentials.
Do not enter real bank credentials. Confirm multiple accounts are returned.
Map checking to checking and savings to savings; credit cards to credit cards.
Sandbox account masks are synthetic and are not real bank account identifiers.

Synchronize. If initial history is not ready, repeat synchronization later on
the same connection, not a new Item. Confirm settled/pending/removed counts,
repeat synchronization, and unchanged accounting reports and journal counts.
The comparison is illustrative: similar CSV rows are not automatically matched.
The API requests 90 days of history, subject to provider availability.
No per-account production cutoff, source matching decisions, scheduled refresh,
production OAuth, update mode or posting integration is implemented yet.

Official references:
https://plaid.com/docs/quickstart/
https://plaid.com/docs/api/products/transactions/
https://plaid.com/docs/api/sandbox/
https://plaid.com/docs/link/
