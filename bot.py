from __future__ import annotations

import logging
import os
import sys
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv

try:
    import oci
    from oci.exceptions import ServiceError
except ImportError:  # pragma: no cover - allows running unit tests without OCI SDK installed
    oci = None

    class ServiceError(Exception):  # type: ignore[no-redef]
        def __init__(self, status: int = 500, code: str = "InternalError", message: str = ""):
            super().__init__(message)
            self.status = status
            self.code = code
            self.message = message


load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("oci-always-free-bot")

ACTIVE_LIFECYCLE_STATES = {"PROVISIONING", "RUNNING", "STARTING", "STOPPING", "STOPPED"}
CAPACITY_ERROR_MARKERS = (
    "out of host capacity",
    "out of capacity",
    "limitexceeded",
    "internalerror",
    "temporarily unavailable",
)


@dataclass
class BotConfig:
    user_ocid: str
    fingerprint: str
    tenancy_ocid: str
    region: str
    private_key_pem: str
    ssh_public_key: str
    compartment_id: str
    subnet_id: str
    image_id: str
    availability_domains: list[str]
    display_name: str
    shape: str
    ocpus: float
    memory_gb: float
    shape_candidates: list[tuple[float, float]]
    boot_volume_gb: int
    os_name: str
    os_version: str
    allow_paid_shape: bool
    skip_if_any_a1_exists: bool
    # Notification channels (all optional)
    ntfy_topic_url: str
    telegram_bot_token: str
    telegram_chat_id: str
    discord_webhook_url: str
    evolution_api_url: str
    evolution_api_key: str
    evolution_instance: str
    notify_whatsapp_number: str


def _parse_bool(val: str | None, default: bool = False) -> bool:
    if val is None or val.strip() == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _normalize_pem(raw: str) -> str:
    cleaned = raw.strip()
    if "\\n" in cleaned and "\n" not in cleaned:
        cleaned = cleaned.replace("\\n", "\n")
    return cleaned


def _parse_shape_candidates(raw: str, default_ocpus: float, default_mem: float) -> list[tuple[float, float]]:
    if not raw.strip():
        return [(default_ocpus, default_mem)]
    parsed: list[tuple[float, float]] = []
    for chunk in raw.split(","):
        part = chunk.strip()
        if not part:
            continue
        if ":" not in part:
            raise ValueError(
                f"Invalid OCI_SHAPE_CANDIDATES entry: '{part}'. "
                "Expected 'OCPU:RAM_GB' pairs separated by commas, e.g. '4:24,2:12,1:6'."
            )
        o_str, m_str = part.split(":", 1)
        parsed.append((float(o_str.strip()), float(m_str.strip())))
    return parsed or [(default_ocpus, default_mem)]


def load_config() -> BotConfig:
    tenancy = os.getenv("OCI_TENANCY_OCID", "").strip()
    ads_raw = os.getenv("OCI_AVAILABILITY_DOMAINS", "").strip()
    ads = [a.strip() for a in ads_raw.split(",") if a.strip()] if ads_raw else []
    ocpus = float(os.getenv("OCI_OCPUS", "2"))
    memory_gb = float(os.getenv("OCI_MEMORY_GB", "12"))
    candidates = _parse_shape_candidates(os.getenv("OCI_SHAPE_CANDIDATES", ""), ocpus, memory_gb)

    cfg = BotConfig(
        user_ocid=os.getenv("OCI_USER_OCID", "").strip(),
        fingerprint=os.getenv("OCI_FINGERPRINT", "").strip(),
        tenancy_ocid=tenancy,
        region=os.getenv("OCI_REGION", "").strip(),
        private_key_pem=_normalize_pem(os.getenv("OCI_PRIVATE_KEY_PEM", "")),
        ssh_public_key=os.getenv("OCI_SSH_PUBLIC_KEY", "").strip(),
        compartment_id=os.getenv("OCI_COMPARTMENT_ID", "").strip() or tenancy,
        subnet_id=os.getenv("OCI_SUBNET_ID", "").strip(),
        image_id=os.getenv("OCI_IMAGE_ID", "").strip(),
        availability_domains=ads,
        display_name=os.getenv("OCI_INSTANCE_DISPLAY_NAME", "oci-free-vps").strip() or "oci-free-vps",
        shape=os.getenv("OCI_SHAPE", "VM.Standard.A1.Flex").strip() or "VM.Standard.A1.Flex",
        ocpus=ocpus,
        memory_gb=memory_gb,
        shape_candidates=candidates,
        boot_volume_gb=int(os.getenv("OCI_BOOT_VOLUME_GB", "100")),
        os_name=os.getenv("OCI_OS_NAME", "Canonical Ubuntu").strip(),
        os_version=os.getenv("OCI_OS_VERSION", "24.04").strip(),
        allow_paid_shape=_parse_bool(os.getenv("OCI_ALLOW_PAID_SHAPE"), default=False),
        skip_if_any_a1_exists=_parse_bool(os.getenv("OCI_SKIP_IF_ANY_A1_EXISTS"), default=True),
        ntfy_topic_url=os.getenv("NTFY_TOPIC_URL", "").strip(),
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", "").strip(),
        discord_webhook_url=os.getenv("DISCORD_WEBHOOK_URL", "").strip(),
        evolution_api_url=os.getenv("EVOLUTION_API_URL", "").strip().rstrip("/"),
        evolution_api_key=os.getenv("EVOLUTION_API_KEY", "").strip(),
        evolution_instance=os.getenv("EVOLUTION_INSTANCE", "").strip(),
        notify_whatsapp_number=os.getenv("NOTIFY_WHATSAPP_NUMBER", "").strip(),
    )
    validate_config(cfg)
    return cfg


def _is_safe_http_url(url: str) -> bool:
    if not url:
        return True
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def validate_config(cfg: BotConfig) -> None:
    missing = [
        name
        for name, val in [
            ("OCI_USER_OCID", cfg.user_ocid),
            ("OCI_FINGERPRINT", cfg.fingerprint),
            ("OCI_TENANCY_OCID", cfg.tenancy_ocid),
            ("OCI_REGION", cfg.region),
            ("OCI_PRIVATE_KEY_PEM", cfg.private_key_pem),
            ("OCI_SSH_PUBLIC_KEY", cfg.ssh_public_key),
        ]
        if not val
    ]
    if missing:
        raise ValueError(f"Missing required environment variables: {', '.join(missing)}")

    if "BEGIN" not in cfg.private_key_pem or "PRIVATE KEY" not in cfg.private_key_pem:
        raise ValueError("OCI_PRIVATE_KEY_PEM does not look like a valid PEM private key.")

    for env_name, url_val in [
        ("NTFY_TOPIC_URL", cfg.ntfy_topic_url),
        ("DISCORD_WEBHOOK_URL", cfg.discord_webhook_url),
        ("EVOLUTION_API_URL", cfg.evolution_api_url),
    ]:
        if not _is_safe_http_url(url_val):
            raise ValueError(f"Invalid URL in {env_name}: must start with http:// or https://.")

    combos = cfg.shape_candidates or [(cfg.ocpus, cfg.memory_gb)]
    if cfg.shape.endswith(".Flex"):
        for cand_ocpus, cand_mem in combos:
            if cand_ocpus <= 0:
                raise ValueError(f"Invalid OCI_OCPUS={cand_ocpus}: must be greater than 0.")
            if cand_mem <= 0:
                raise ValueError(f"Invalid OCI_MEMORY_GB={cand_mem}: must be greater than 0.")
    if cfg.boot_volume_gb < 50:
        raise ValueError(f"Invalid OCI_BOOT_VOLUME_GB={cfg.boot_volume_gb}: OCI minimum is 50 GB.")

    # Always Free safety guard to prevent accidental billing
    if not cfg.allow_paid_shape:
        if cfg.shape == "VM.Standard.A1.Flex":
            for cand_ocpus, cand_mem in combos:
                if cand_ocpus > 4:
                    raise ValueError(
                        f"Always Free safety guard: OCI_OCPUS={cand_ocpus} exceeds the free tier limit (1-4)."
                    )
                if cand_mem > 24:
                    raise ValueError(
                        f"Always Free safety guard: OCI_MEMORY_GB={cand_mem} exceeds the free tier limit (1-24 GB)."
                    )
        elif cfg.shape != "VM.Standard.E2.1.Micro":
            raise ValueError(
                f"Always Free safety guard: shape '{cfg.shape}' is not Always Free. "
                "Use 'VM.Standard.A1.Flex' or 'VM.Standard.E2.1.Micro', or set OCI_ALLOW_PAID_SHAPE=true."
            )
        if cfg.boot_volume_gb > 200:
            raise ValueError(
                f"Always Free safety guard: OCI_BOOT_VOLUME_GB={cfg.boot_volume_gb} must be between 50 and 200 GB."
            )


def build_oci_sdk_config(cfg: BotConfig) -> dict[str, Any]:
    """Build an in-memory OCI SDK config using key_content (never writes private keys to disk)."""
    return {
        "user": cfg.user_ocid,
        "key_content": cfg.private_key_pem,
        "fingerprint": cfg.fingerprint,
        "tenancy": cfg.tenancy_ocid,
        "region": cfg.region,
    }


def is_capacity_or_transient_error(exc: Exception) -> bool:
    status = getattr(exc, "status", None)
    code = str(getattr(exc, "code", "") or "").lower()
    msg = str(getattr(exc, "message", "") or str(exc)).lower()
    if status == 429 or "toomanyrequests" in code:
        return True
    if status in (500, 502, 503, 504):
        return True
    return any(marker in msg or marker in code for marker in CAPACITY_ERROR_MARKERS)


def send_notifications(cfg: BotConfig, title: str, message: str) -> None:
    """Send launch notification to all configured channels (never logs webhook URLs or tokens)."""
    if cfg.ntfy_topic_url and _is_safe_http_url(cfg.ntfy_topic_url):
        try:
            requests.post(
                cfg.ntfy_topic_url,
                data=message.encode("utf-8"),
                headers={"Title": title, "Priority": "high", "Tags": "white_check_mark,computer"},
                timeout=15,
            )
            logger.info("Notification sent via ntfy.")
        except Exception as exc:
            logger.warning("Failed to send ntfy notification (%s).", type(exc).__name__)

    if cfg.telegram_bot_token and cfg.telegram_chat_id:
        try:
            requests.post(
                f"https://api.telegram.org/bot{cfg.telegram_bot_token}/sendMessage",
                json={"chat_id": cfg.telegram_chat_id, "text": f"{title}\n\n{message}"},
                timeout=15,
            )
            logger.info("Notification sent via Telegram.")
        except Exception as exc:
            # Never log exc directly because requests exceptions may contain the bot token URL
            logger.warning("Failed to send Telegram notification (%s).", type(exc).__name__)

    if cfg.discord_webhook_url and _is_safe_http_url(cfg.discord_webhook_url):
        try:
            requests.post(
                cfg.discord_webhook_url,
                json={"content": f"**{title}**\n{message}"},
                timeout=15,
            )
            logger.info("Notification sent via Discord.")
        except Exception as exc:
            logger.warning("Failed to send Discord notification (%s).", type(exc).__name__)

    if cfg.evolution_api_url and _is_safe_http_url(cfg.evolution_api_url) and cfg.evolution_instance and cfg.notify_whatsapp_number:
        try:
            headers = {"Content-Type": "application/json"}
            if cfg.evolution_api_key:
                headers["apikey"] = cfg.evolution_api_key
            requests.post(
                f"{cfg.evolution_api_url}/message/sendText/{cfg.evolution_instance}",
                headers=headers,
                json={"number": cfg.notify_whatsapp_number, "text": f"*{title}*\n\n{message}"},
                timeout=15,
            )
            logger.info("Notification sent via WhatsApp (Evolution API).")
        except Exception as exc:
            logger.warning("Failed to send WhatsApp notification (%s).", type(exc).__name__)


def disable_github_workflow_if_in_actions() -> bool:
    """Automatically disable this GitHub Actions workflow once the VPS is created."""
    if os.getenv("GITHUB_ACTIONS", "").lower() != "true":
        return False

    token = os.getenv("GITHUB_TOKEN", "").strip()
    repo = os.getenv("GITHUB_REPOSITORY", "").strip()
    workflow_file = os.getenv("GITHUB_WORKFLOW_FILENAME", "oci-vps-retry.yml").strip()
    if not token or not repo or not workflow_file:
        logger.warning("Missing GITHUB_TOKEN or GITHUB_REPOSITORY; skipping workflow auto-disable.")
        return False

    url = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow_file}/disable"
    try:
        resp = requests.put(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=15,
        )
        if resp.status_code in (200, 204):
            logger.info("Workflow '%s' disabled automatically in GitHub Actions.", workflow_file)
            return True
        logger.warning("Could not disable workflow (HTTP %s): %s", resp.status_code, resp.text)
    except Exception as exc:
        logger.warning("Error disabling GitHub Actions workflow: %s", exc)
    return False


def find_existing_instance(compute_client: Any, cfg: BotConfig) -> Any | None:
    resp = compute_client.list_instances(compartment_id=cfg.compartment_id)
    for inst in resp.data or []:
        if inst.lifecycle_state not in ACTIVE_LIFECYCLE_STATES:
            continue
        if inst.display_name == cfg.display_name:
            return inst
        if cfg.skip_if_any_a1_exists and cfg.shape == "VM.Standard.A1.Flex" and inst.shape == "VM.Standard.A1.Flex":
            return inst
    return None


def resolve_availability_domains(identity_client: Any, cfg: BotConfig) -> list[str]:
    if cfg.availability_domains:
        return cfg.availability_domains
    resp = identity_client.list_availability_domains(compartment_id=cfg.compartment_id)
    ads = [ad.name for ad in (resp.data or []) if getattr(ad, "name", None)]
    if not ads:
        raise RuntimeError(f"No Availability Domains found in region '{cfg.region}'.")
    return ads


def resolve_subnet_id(vnet_client: Any, cfg: BotConfig) -> str:
    if cfg.subnet_id:
        return cfg.subnet_id
    resp = vnet_client.list_subnets(compartment_id=cfg.compartment_id)
    subnets = resp.data or []
    for s in subnets:
        if not getattr(s, "prohibit_public_ip_on_vnic", False):
            logger.info("Auto-discovered public subnet: %s (%s)", s.display_name, s.id)
            return s.id
    if subnets:
        return subnets[0].id
    raise RuntimeError(
        "No Subnet found in compartment. Create a VCN with Internet Connectivity in OCI Console "
        "or set OCI_SUBNET_ID explicitly."
    )


def resolve_image_id(compute_client: Any, cfg: BotConfig) -> str:
    if cfg.image_id:
        return cfg.image_id
    resp = compute_client.list_images(
        compartment_id=cfg.compartment_id,
        operating_system=cfg.os_name,
        operating_system_version=cfg.os_version,
        shape=cfg.shape,
        sort_by="TIMECREATED",
        sort_order="DESC",
    )
    images = resp.data or []
    if not images:
        raise RuntimeError(
            f"No image found for {cfg.os_name} {cfg.os_version} with shape {cfg.shape}. "
            "Set OCI_IMAGE_ID manually."
        )
    chosen = images[0]
    logger.info("Auto-discovered OS image: %s (%s)", chosen.display_name, chosen.id)
    return chosen.id


def try_fetch_public_ip(compute_client: Any, vnet_client: Any, compartment_id: str, instance_id: str) -> str | None:
    """Wait briefly (best-effort) to fetch the newly allocated public IP."""
    for _ in range(4):
        try:
            attachments = compute_client.list_vnic_attachments(
                compartment_id=compartment_id,
                instance_id=instance_id,
            ).data
            if attachments:
                vnic_id = attachments[0].vnic_id
                if vnic_id:
                    vnic = vnet_client.get_vnic(vnic_id).data
                    if getattr(vnic, "public_ip", None):
                        return vnic.public_ip
        except Exception:
            pass
        time.sleep(5)
    return None


def run_attempt(
    cfg: BotConfig,
    *,
    compute_client: Any | None = None,
    identity_client: Any | None = None,
    vnet_client: Any | None = None,
    notify_fn=send_notifications,
    disable_fn=disable_github_workflow_if_in_actions,
) -> dict[str, Any]:
    """Run one launch attempt across all configured shapes and Availability Domains.

    Returns a dict with `status`:
      - `already_exists` -> matching instance already exists (disables workflow, exit 0)
      - `created`        -> instance created (sends notifications & disables workflow, exit 0)
      - `out_of_capacity`-> region out of capacity on this cycle (exit 0 to avoid alert spam)
      - `fatal_error`    -> authentication or configuration error (exit 1 to alert user)
    """
    if compute_client is None or identity_client is None or vnet_client is None:
        if oci is None:
            raise RuntimeError("The 'oci' package is not installed. Run: pip install -r requirements.txt")
        sdk_cfg = build_oci_sdk_config(cfg)
        oci.config.validate_config(sdk_cfg)
        compute_client = compute_client or oci.core.ComputeClient(sdk_cfg)
        identity_client = identity_client or oci.identity.IdentityClient(sdk_cfg)
        vnet_client = vnet_client or oci.core.VirtualNetworkClient(sdk_cfg)

    # 1. Idempotency check: stop immediately if the VPS already exists
    existing = find_existing_instance(compute_client, cfg)
    if existing is not None:
        logger.info(
            "Instance already exists: %s (id=%s, state=%s). Skipping launch.",
            existing.display_name,
            existing.id,
            existing.lifecycle_state,
        )
        disable_fn()
        return {"status": "already_exists", "instance_id": existing.id}

    ads = resolve_availability_domains(identity_client, cfg)
    subnet_id = resolve_subnet_id(vnet_client, cfg)
    image_id = resolve_image_id(compute_client, cfg)

    is_flex = cfg.shape.endswith(".Flex")
    combos = cfg.shape_candidates if is_flex else [(cfg.ocpus, cfg.memory_gb)]
    combos_label = (
        ", ".join(f"{o:g} OCPU / {m:g} GB" for o, m in combos) if is_flex else "fixed shape"
    )
    logger.info(
        "Starting launch attempt for '%s' (%s: [%s]) across %d AD(s) in region %s...",
        cfg.display_name,
        cfg.shape,
        combos_label,
        len(ads),
        cfg.region,
    )

    rate_limited = False
    for cand_ocpus, cand_mem in combos:
        if rate_limited:
            break
        for ad in ads:
            try:
                if oci is not None:
                    shape_cfg = (
                        oci.core.models.LaunchInstanceShapeConfigDetails(
                            ocpus=cand_ocpus,
                            memory_in_gbs=cand_mem,
                        )
                        if is_flex
                        else None
                    )
                    details = oci.core.models.LaunchInstanceDetails(
                        availability_domain=ad,
                        compartment_id=cfg.compartment_id,
                        display_name=cfg.display_name,
                        shape=cfg.shape,
                        shape_config=shape_cfg,
                        create_vnic_details=oci.core.models.CreateVnicDetails(
                            subnet_id=subnet_id,
                            assign_public_ip=True,
                        ),
                        source_details=oci.core.models.InstanceSourceViaImageDetails(
                            source_type="image",
                            image_id=image_id,
                            boot_volume_size_in_gbs=cfg.boot_volume_gb,
                        ),
                        metadata={"ssh_authorized_keys": cfg.ssh_public_key},
                    )
                else:
                    details = {
                        "availability_domain": ad,
                        "compartment_id": cfg.compartment_id,
                        "display_name": cfg.display_name,
                        "shape": cfg.shape,
                        "ocpus": cand_ocpus,
                        "memory_in_gbs": cand_mem,
                        "subnet_id": subnet_id,
                        "image_id": image_id,
                    }

                size_desc = f"{cand_ocpus:g} OCPU / {cand_mem:g} GB" if is_flex else cfg.shape
                logger.info("Trying %s in %s...", size_desc, ad)
                created = compute_client.launch_instance(details).data
                public_ip = try_fetch_public_ip(compute_client, vnet_client, cfg.compartment_id, created.id)

                msg = (
                    f"Your Oracle Cloud VPS has been created!\n"
                    f"Name: {cfg.display_name}\n"
                    f"Region / AD: {cfg.region} ({ad})\n"
                    f"Shape: {cfg.shape} ({size_desc})\n"
                    f"Public IP: {public_ip or 'allocating (check OCI Console)'}\n"
                    f"Instance OCID: {created.id}"
                )
                logger.info(msg)
                notify_fn(cfg, "Oracle Cloud VPS Created!", msg)
                disable_fn()
                return {
                    "status": "created",
                    "instance_id": created.id,
                    "ad": ad,
                    "ocpus": cand_ocpus,
                    "memory_gb": cand_mem,
                    "public_ip": public_ip,
                }

            except Exception as exc:
                if is_capacity_or_transient_error(exc):
                    logger.info(
                        "No capacity for %s in %s (%s).",
                        size_desc,
                        ad,
                        getattr(exc, "message", exc),
                    )
                    if getattr(exc, "status", None) == 429:
                        logger.info("Rate limit (429) reached — stopping current cycle gracefully.")
                        rate_limited = True
                        break
                    continue

                logger.error("Fatal OCI API error in %s: %s", ad, exc)
                return {"status": "fatal_error", "error": str(exc)}

    logger.info("Region %s still out of capacity in this cycle.", cfg.region)
    return {"status": "out_of_capacity"}


def main() -> int:
    try:
        cfg = load_config()
    except Exception as exc:
        logger.error("Configuration error: %s", exc)
        return 1

    attempts_per_run = max(1, min(10, int(os.getenv("OCI_ATTEMPTS_PER_RUN", "2"))))
    retry_delay = max(5, min(60, int(os.getenv("OCI_RETRY_DELAY_SECONDS", "20"))))

    for attempt in range(1, attempts_per_run + 1):
        logger.info("=== Attempt %d/%d ===", attempt, attempts_per_run)
        result = run_attempt(cfg)
        if result["status"] in ("created", "already_exists"):
            return 0
        if result["status"] == "fatal_error":
            return 1
        if attempt < attempts_per_run:
            logger.info("Waiting %ds before next attempt...", retry_delay)
            time.sleep(retry_delay)

    return 0


if __name__ == "__main__":
    sys.exit(main())
