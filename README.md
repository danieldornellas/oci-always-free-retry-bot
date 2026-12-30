# OCI Always Free VPS Auto-Retry Bot

A lightweight, secure Python bot + GitHub Actions workflow that automatically retries creating an **Oracle Cloud Infrastructure (OCI)** compute instance when your home region returns `Out of host capacity`.

Runs 24/7 for free on GitHub Actions, sends your new VPS public IP as soon as it launches, and **automatically disables its own schedule** once the instance is created.

---

## Features

- **Zero-cost cloud execution:** Runs on GitHub Actions (`7,37 * * * *` off-peak schedule — ~1,440 min/month, within GitHub's 2,000 free private-repo minutes).
- **Automatic Shape Fallback:** Try a larger size first (e.g., `2 OCPU / 12 GB`) and automatically fall back to a smaller size (e.g., `1 OCPU / 6 GB`) in the same run if the larger block isn't available.
- **Availability Domain Rotation:** Automatically discovers and cycles through every Availability Domain (AD) in your region.
- **Auto-Discovery:** Automatically finds your VCN's public subnet and the latest OS image (no need to hunt for regional Image OCIDs).
- **Always Free Safety Guard:** Refuses to launch paid shapes or exceed free-tier limits (`> 4 OCPU`, `> 24 GB RAM`, or `> 200 GB` boot volume) unless you explicitly opt in (`OCI_ALLOW_PAID_SHAPE=true`).
- **Idempotent & Auto-Stop:** Checks existing instances before launching to avoid duplicates, and disables the GitHub Actions workflow automatically once created.
- **In-Memory Key Handling:** Loads your OCI private key directly into memory (`key_content`) without writing `.pem` files to disk.
- **Multi-Channel Notifications:** Sends the public IP and Instance OCID via **Telegram**, **ntfy.sh**, **Discord**, or **WhatsApp (Evolution API v2)**.

---

## Choosing Your Instance (Shapes, Sizes & Examples)

You don't need to edit `bot.py` to change the VPS size, shape, or OS. Simply set **Repository Variables** in GitHub (**Settings → Secrets and variables → Actions → Variables** tab) or in your local `.env`.

### Always Free Eligible Shapes on OCI

| Shape | Architecture | Free Tier Allowance | Best For |
|---|---|---|---|
| `VM.Standard.A1.Flex` | ARM64 (`aarch64`) | Up to **4 OCPUs** and **24 GB RAM** total (can be 1 large VM or split across multiple smaller VMs) | Web apps, Docker stacks, APIs, databases, bots |
| `VM.Standard.E2.1.Micro` | AMD x86_64 | Up to **2 instances** (1/8 OCPU, 1 GB RAM each) | Lightweight proxies, monitoring, x86-only tools |

> **Boot Volume:** OCI Always Free includes **200 GB total** block storage across your account (`50`–`200` GB per instance).

---

### Configuration Examples

#### Example 1: Smart Automatic Fallback (Recommended for busy regions)
Tries **2 OCPU / 12 GB** first; if OCI returns `Out of host capacity`, immediately tries **1 OCPU / 6 GB** in the same cycle. Smaller blocks are often allocated much faster, and you can resize the instance up later in the OCI Console.

```text
OCI_SHAPE = VM.Standard.A1.Flex
OCI_SHAPE_CANDIDATES = 2:12,1:6
OCI_BOOT_VOLUME_GB = 100
```

#### Example 2: Full Fallback Ladder (`4/24 → 2/12 → 1/6`)
Grabs the maximum Always Free ARM instance if available, otherwise settles for `2/12` or `1/6`:

```text
OCI_SHAPE = VM.Standard.A1.Flex
OCI_SHAPE_CANDIDATES = 4:24,2:12,1:6
OCI_BOOT_VOLUME_GB = 100
```

#### Example 3: Maximum Always Free ARM Only (`4 OCPU / 24 GB RAM`)
Only launches when a full 4 OCPU / 24 GB slot opens:

```text
OCI_SHAPE = VM.Standard.A1.Flex
OCI_OCPUS = 4
OCI_MEMORY_GB = 24
OCI_SHAPE_CANDIDATES = 4:24
OCI_BOOT_VOLUME_GB = 200
```

#### Example 4: Balanced ARM Only (`2 OCPU / 12 GB RAM`)
Ideal if you plan to leave half your free quota available for a second VPS later:

```text
OCI_SHAPE = VM.Standard.A1.Flex
OCI_OCPUS = 2
OCI_MEMORY_GB = 12
OCI_SHAPE_CANDIDATES = 2:12
OCI_BOOT_VOLUME_GB = 100
```

#### Example 5: Always Free AMD x86 (`VM.Standard.E2.1.Micro`)
Fixed x86_64 instance (1/8 OCPU, 1 GB RAM). `OCI_OCPUS`, `OCI_MEMORY_GB`, and `OCI_SHAPE_CANDIDATES` are ignored for fixed shapes:

```text
OCI_SHAPE = VM.Standard.E2.1.Micro
OCI_BOOT_VOLUME_GB = 50
OCI_OS_NAME = Canonical Ubuntu
OCI_OS_VERSION = 24.04
```

#### Example 6: Choosing a Different Operating System or Specific Image
By default the bot auto-selects the newest **Canonical Ubuntu 24.04** image compatible with your chosen shape. You can switch OS via variables:

- **Ubuntu 22.04 LTS:**
  ```text
  OCI_OS_NAME = Canonical Ubuntu
  OCI_OS_VERSION = 22.04
  ```
- **Oracle Linux 9:**
  ```text
  OCI_OS_NAME = Oracle Linux
  OCI_OS_VERSION = 9
  ```
- **Exact Image OCID** (overrides `OCI_OS_NAME` / `OCI_OS_VERSION`): set `OCI_IMAGE_ID` as a Secret/Variable with the regional Image OCID from [Oracle Cloud Images](https://docs.oracle.com/en-us/iaas/images/).

#### Example 7: Paid / Non-Free Shapes (Opt-In Only)
To prevent surprise bills, the bot refuses shapes or sizes outside the Always Free tier by default. If you intentionally want a paid shape (e.g., `VM.Standard.E4.Flex` or `8 OCPU / 32 GB`):

```text
OCI_ALLOW_PAID_SHAPE = true
OCI_SHAPE = VM.Standard.E4.Flex
OCI_SHAPE_CANDIDATES = 4:32
OCI_BOOT_VOLUME_GB = 150
```

---

## Quick Setup (GitHub Actions)

### 1. Ensure You Have a VCN in Oracle Cloud
If you haven't created a Virtual Cloud Network yet:
1. Open **OCI Console → Networking → Virtual Cloud Networks**.
2. Click **Start VCN Wizard → Create VCN with Internet Connectivity** and complete the wizard.
3. The bot will automatically discover the created **Public Subnet**.

### 2. Generate an OCI API Key
1. In the OCI Console, click your **Profile icon (top right) → My Profile → API Keys → Add API Key**.
2. Choose **Generate API Key Pair**, click **Download Private Key** (`.pem`), then click **Add**.
3. Copy the 4 values shown in the configuration preview:
   - `user` → `OCI_USER_OCID`
   - `fingerprint` → `OCI_FINGERPRINT`
   - `tenancy` → `OCI_TENANCY_OCID`
   - `region` → `OCI_REGION` (e.g. `us-ashburn-1`, `eu-frankfurt-1`, `sa-saopaulo-1`)

### 3. Generate an SSH Key Pair (if you don't have one)
```bash
ssh-keygen -t ed25519 -C "oci-vps" -f ~/.ssh/oci_vps_ed25519
cat ~/.ssh/oci_vps_ed25519.pub
```
Copy the output (`ssh-ed25519 AAAA...`) — this will be `OCI_SSH_PUBLIC_KEY`.

### 4. Create a **Private** Repository on GitHub
Fork or push this repository into a **private** GitHub repository so your workflow logs stay private.

### 5. Add Required Repository Secrets
Go to **Settings → Secrets and variables → Actions → Secrets** and add:

| Secret | Description |
|---|---|
| `OCI_USER_OCID` | `user` OCID from OCI API Key preview |
| `OCI_FINGERPRINT` | `fingerprint` from OCI API Key preview |
| `OCI_TENANCY_OCID` | `tenancy` OCID from OCI API Key preview |
| `OCI_REGION` | Region identifier (e.g. `us-ashburn-1`, `sa-saopaulo-1`) |
| `OCI_PRIVATE_KEY_PEM` | Full contents of the downloaded `.pem` private key |
| `OCI_SSH_PUBLIC_KEY` | Your public SSH key (`ssh-ed25519 AAAA...`) |

**Optional Secrets (Overrides & Notifications):**
- `OCI_COMPARTMENT_ID` — only if launching in a child compartment instead of root tenancy
- `OCI_SUBNET_ID` — only if you want to pin a specific subnet
- `OCI_IMAGE_ID` — only if you want to pin a specific Image OCID
- **Telegram:** `TELEGRAM_BOT_TOKEN` (from `@BotFather`) + `TELEGRAM_CHAT_ID` (from `@userinfobot`; send `/start` to your bot first)
- **ntfy.sh:** `NTFY_TOPIC_URL` (e.g. `https://ntfy.sh/your-secret-topic`)
- **Discord:** `DISCORD_WEBHOOK_URL`
- **WhatsApp (Evolution API v2):** `EVOLUTION_API_URL`, `EVOLUTION_API_KEY`, `EVOLUTION_INSTANCE`, `NOTIFY_WHATSAPP_NUMBER`

### 6. Test Your Setup
1. Open **Actions → OCI Always Free VPS Auto-Retry Bot → Run workflow**.
2. Inspect the run log:
   - **Green check** with `No capacity for ... (Out of host capacity.)` means your credentials, subnet, and OS image are working properly and retries are active!
   - **Red failure** with `401 NotAuthenticated` means one of the 6 OCI secrets needs fixing.

---

## Optional: Windows Task Scheduler Backup Trigger

GitHub Actions' free `schedule:` cron can occasionally be delayed or skipped on newly created private repositories. If you want guaranteed retries every 25 minutes whenever your Windows PC is powered on, this repository includes a ready-to-use helper script: [`scripts/windows_backup_trigger.ps1`](scripts/windows_backup_trigger.ps1).

### How it works
- Checks the GitHub workflow state via GitHub CLI (`gh`).
- Only triggers `workflow_dispatch` if **no run is in progress** and the **last run was more than 22 minutes ago** (so it never duplicates GitHub's native cron).
- **Auto-disables itself:** as soon as the VPS is created and the GitHub workflow disables itself, the script automatically disables the Windows Scheduled Task too.

### Setup (Windows PowerShell)

1. Install and sign in to [GitHub CLI (`gh`)](https://cli.github.com/):
   ```powershell
   gh auth login
   ```
2. Register the background scheduled task (runs hidden every 25 minutes — replace the script path and `YOUR_GITHUB_USER/YOUR_PRIVATE_REPO`):
   ```powershell
   $ScriptPath = "C:\path\to\oci-always-free-retry-bot\scripts\windows_backup_trigger.ps1"
   $Repo       = "YOUR_GITHUB_USER/YOUR_PRIVATE_REPO"
   $TaskName   = "OCI-VPS-Bot-GitHub-Backup"

   $action   = New-ScheduledTaskAction -Execute "powershell.exe" `
                 -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$ScriptPath`" -Repo `"$Repo`""
   $trigger  = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) `
                 -RepetitionInterval (New-TimeSpan -Minutes 25)
   $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
                 -StartWhenAvailable -MultipleInstances IgnoreNew

   Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force
   ```
3. Useful commands to inspect or remove the task later:
   ```powershell
   # Check status & next run time
   Get-ScheduledTask -TaskName "OCI-VPS-Bot-GitHub-Backup"
   Get-ScheduledTaskInfo -TaskName "OCI-VPS-Bot-GitHub-Backup"

   # Remove the scheduled task completely
   Unregister-ScheduledTask -TaskName "OCI-VPS-Bot-GitHub-Backup" -Confirm:$false
   ```

---

## Running Locally & Testing

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# Run unit tests (no OCI account required)
pytest -v

# Run locally against OCI using a local .env file
cp .env.example .env
python bot.py
```

---

## Tips & Troubleshooting

- **`429 TooManyRequests`:** Keep `OCI_ATTEMPTS_PER_RUN=2` and `OCI_RETRY_DELAY_SECONDS=20` (default) so you stay under OCI's per-minute launch burst limit.
- **GitHub Actions `schedule` delays:** GitHub's free cron scheduler can delay or occasionally skip runs on newly created repositories. You can always trigger runs manually via **Run workflow** or disable and re-enable the workflow once to prompt GitHub to index the schedule.
- **Opening HTTP/HTTPS on your new Ubuntu VPS:** Once created, remember OCI blocks ports `80` and `443` in **two places**:
  1. OCI Console → **Networking → VCN → Security Lists → Default Security List → Add Ingress Rules** (`0.0.0.0/0`, TCP `80,443`).
  2. Inside Ubuntu: open `iptables` for TCP `80` and `443` (`iptables-persistent`).
- **Security:** Never commit `.env`, `.pem`, or `.key` files. Always store credentials in GitHub Secrets.

## License

[MIT](LICENSE)
