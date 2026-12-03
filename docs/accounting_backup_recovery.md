# Accounting backup and recovery runbook

## Before enabling
- Confirm the hosted app uses config.settings_accounting_hosted and the dedicated rehearsal database and role.
- Confirm pg_dump and pg_restore are installed and compatible with the server.
- Set runtime ACCOUNTING_BACKUP_ENABLED=yes, DO_SPACES_BUCKET=pforbesbooks-reports, DO_SPACES_REGION=nyc3, and encrypted DO_SPACES_KEY and DO_SPACES_SECRET. Never put credential values in Git or command arguments.
- Verify private bucket permissions and access from the hosted app.
- Create a manual backup from Database Backup & Recovery, verify its history status, download it and retain a separate protected copy.

## Scheduling
Run the following using the same dedicated hosted configuration and secret environment:
`python manage.py backup_accounting_database --daily --settings=config.settings_accounting_hosted`

Configure a supported scheduled execution environment separately. Verify exit status, logs and the appearance of a new verified archive. A skipped run means a verified archive exists for the current local day. Do not assume the schedule exists just because this command is installed. Review backup history regularly. Retain existing backups; configure retention only after agreeing a policy.

## Recovery rehearsal
1. Download a verified archive, preserve the original, and compare SHA-256 with its verified marker using a trusted authenticated storage session.
2. Use compatible PostgreSQL tools. Read the entire archive using pg_restore --file to a disposable output (NUL on Windows, /dev/null on Unix). Archive readability is not a database restore.
3. Create a NEW isolated recovery database, never the original operations database or the active accounting database. Use a restricted recovery role and confirm current_database() and current_user before proceeding.
4. Restore the archive with pg_restore --exit-on-error --single-transaction --no-owner --no-privileges --dbname=<isolated recovery database>. Supply credentials through approved secure mechanisms. Do not use --clean or --create. If managed-service-specific SQL is incompatible, stop and review the exact error; preserve the original archive.
5. Verify schema and migration history, counts of accounts, journals, journal lines, receipts, import rows and mappings against a contemporaneous baseline. Check that posted journals balance, trial balance debits equal credits, and the balance sheet balances. Compare key account balances to the saved baseline.
6. Do not connect a recovery database to live integrations or run transaction retrieval. It contains sensitive financial records and possibly encrypted connection tokens.
7. Record archive identity, date, recovery target, counts, financial checks, result and operator. Protect or securely remove the isolated copy under an agreed retention policy.
8. Production recovery is a separate approved incident procedure: preserve current state, assess data loss since backup, test recovery, and explicitly authorize cutover. Do not restore over an active database.

Database archives do not contain external uploaded media, app configuration, or encryption keys. Protect those independently. Spaces archives contain sensitive database contents; private access is not a substitute for independent retention and recovery planning.
