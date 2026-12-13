# OCI ARM Automation

A capacity-aware Oracle Cloud ARM provisioning helper extracted from an existing automation. Defaults to dry-run and requires an existing regional public subnet. No scheduled workflow is enabled.

Install Python 3.10+ and `pip install -r requirements.txt`. Supply `OCI_USER`, `OCI_TENANCY`, `OCI_FINGERPRINT`, `OCI_API_PRIVATE_KEY`, `OCI_REGION`, `OCI_NETWORK_NAME`, `SSH_PUBLIC_KEY`, and `RETRY_UNTIL_UTC` (future ISO UTC timestamp) via secure environment variables. Optional `OCI_INSTANCE_NAME` defaults to `arm-worker`.

Run `python retry.py` for preflight checks. Only set `DRY_RUN=false` after reviewing the configuration, network exposure and current OCI pricing. The helper requests 1 OCPU, 6 GB RAM and 50 GB storage, and checks existing ARM instances and storage usage. These checks do not guarantee zero charges. Capacity failures return a retry result; use bounded, infrequent retries and respect rate limits. Never commit credentials. Restrict SSH access through your network rules.
