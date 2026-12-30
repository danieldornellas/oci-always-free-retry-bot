from __future__ import annotations

from types import SimpleNamespace

import pytest

import bot


def _base_cfg(**overrides) -> bot.BotConfig:
    defaults = dict(
        user_ocid="ocid1.user.oc1..example",
        fingerprint="aa:bb:cc:dd:ee:ff",
        tenancy_ocid="ocid1.tenancy.oc1..example",
        region="us-ashburn-1",
        private_key_pem="-----BEGIN PRIVATE KEY-----\nTEST\n-----END PRIVATE KEY-----",
        ssh_public_key="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey user@example.com",
        compartment_id="ocid1.tenancy.oc1..example",
        subnet_id="ocid1.subnet.oc1..sub1",
        image_id="ocid1.image.oc1..img1",
        availability_domains=["AD-1", "AD-2"],
        display_name="oci-free-vps",
        shape="VM.Standard.A1.Flex",
        ocpus=4.0,
        memory_gb=24.0,
        shape_candidates=[(4.0, 24.0)],
        boot_volume_gb=100,
        os_name="Canonical Ubuntu",
        os_version="24.04",
        allow_paid_shape=False,
        skip_if_any_a1_exists=True,
        ntfy_topic_url="",
        telegram_bot_token="",
        telegram_chat_id="",
        discord_webhook_url="",
        evolution_api_url="",
        evolution_api_key="",
        evolution_instance="",
        notify_whatsapp_number="",
    )
    defaults.update(overrides)
    return bot.BotConfig(**defaults)


class FakeCompute:
    def __init__(self, existing=None, behavior=None):
        self.existing = existing or []
        self.behavior = behavior or {}
        self.attempts: list[str] = []

    def list_instances(self, compartment_id):
        return SimpleNamespace(data=self.existing)

    def launch_instance(self, details):
        ad = details["availability_domain"] if isinstance(details, dict) else details.availability_domain
        self.attempts.append(ad)
        outcome = self.behavior.get(ad)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(data=SimpleNamespace(id=outcome or "ocid1.instance.oc1..created"))

    def list_vnic_attachments(self, compartment_id, instance_id):
        return SimpleNamespace(data=[SimpleNamespace(vnic_id="vnic-1")])


class FakeIdentity:
    def list_availability_domains(self, compartment_id):
        return SimpleNamespace(data=[SimpleNamespace(name="AD-1"), SimpleNamespace(name="AD-2")])


class FakeVnet:
    def list_subnets(self, compartment_id):
        return SimpleNamespace(
            data=[SimpleNamespace(id="ocid1.subnet.oc1..auto", display_name="public-subnet", prohibit_public_ip_on_vnic=False)]
        )

    def get_vnic(self, vnic_id):
        return SimpleNamespace(data=SimpleNamespace(public_ip="203.0.113.42"))


def test_always_free_guard_blocks_paid_limits():
    with pytest.raises(ValueError, match="OCI_OCPUS"):
        bot.validate_config(_base_cfg(ocpus=8, shape_candidates=[(8.0, 24.0)]))

    with pytest.raises(ValueError, match="OCI_MEMORY_GB"):
        bot.validate_config(_base_cfg(memory_gb=32, shape_candidates=[(2.0, 32.0)]))

    with pytest.raises(ValueError, match="OCI_BOOT_VOLUME_GB"):
        bot.validate_config(_base_cfg(boot_volume_gb=300))

    with pytest.raises(ValueError, match="not Always Free"):
        bot.validate_config(_base_cfg(shape="VM.Standard3.Flex"))

    # Allowed when explicitly opted into paid shapes
    bot.validate_config(_base_cfg(ocpus=8, memory_gb=32, shape_candidates=[(8.0, 32.0)], allow_paid_shape=True))
    # Fixed Always Free AMD shape passes validation
    bot.validate_config(_base_cfg(shape="VM.Standard.E2.1.Micro", boot_volume_gb=50))


def test_shape_fallback_tries_larger_then_smaller():
    err_capacity = bot.ServiceError(status=500, code="InternalError", message="Out of host capacity.")

    class ShapeAwareCompute(FakeCompute):
        def launch_instance(self, details):
            ocpus = details["ocpus"] if isinstance(details, dict) else details.shape_config.ocpus
            mem = details["memory_in_gbs"] if isinstance(details, dict) else details.shape_config.memory_in_gbs
            self.attempts.append(f"{ocpus:g}:{mem:g}")
            if ocpus > 1.0:
                raise err_capacity
            return SimpleNamespace(data=SimpleNamespace(id="ocid1.instance.oc1..fallback16"))

    compute = ShapeAwareCompute()
    res = bot.run_attempt(
        _base_cfg(
            availability_domains=["AD-1"],
            ocpus=4.0,
            memory_gb=24.0,
            shape_candidates=[(4.0, 24.0), (2.0, 12.0), (1.0, 6.0)],
        ),
        compute_client=compute,
        identity_client=FakeIdentity(),
        vnet_client=FakeVnet(),
        notify_fn=lambda *a: None,
        disable_fn=lambda: True,
    )
    assert res["status"] == "created"
    assert res["ocpus"] == 1.0
    assert res["memory_gb"] == 6.0
    assert compute.attempts == ["4:24", "2:12", "1:6"]


def test_skips_if_instance_already_exists_and_disables_workflow():
    existing = [
        SimpleNamespace(
            id="ocid1.instance.oc1..existing",
            display_name="oci-free-vps",
            shape="VM.Standard.A1.Flex",
            lifecycle_state="RUNNING",
        )
    ]
    compute = FakeCompute(existing=existing)
    disabled = []

    res = bot.run_attempt(
        _base_cfg(),
        compute_client=compute,
        identity_client=FakeIdentity(),
        vnet_client=FakeVnet(),
        notify_fn=lambda *a: None,
        disable_fn=lambda: disabled.append(True) or True,
    )
    assert res["status"] == "already_exists"
    assert compute.attempts == []
    assert disabled == [True]


def test_rotates_ads_on_out_of_host_capacity_and_notifies_public_ip():
    err_capacity = bot.ServiceError(status=500, code="InternalError", message="Out of host capacity.")
    compute = FakeCompute(behavior={"AD-1": err_capacity, "AD-2": "ocid1.instance.oc1..ok"})
    notifications = []
    disabled = []

    res = bot.run_attempt(
        _base_cfg(),
        compute_client=compute,
        identity_client=FakeIdentity(),
        vnet_client=FakeVnet(),
        notify_fn=lambda cfg, title, msg: notifications.append((title, msg)),
        disable_fn=lambda: disabled.append(True) or True,
    )
    assert res["status"] == "created"
    assert res["ad"] == "AD-2"
    assert res["public_ip"] == "203.0.113.42"
    assert compute.attempts == ["AD-1", "AD-2"]
    assert len(notifications) == 1
    assert "203.0.113.42" in notifications[0][1]
    assert disabled == [True]


def test_all_ads_out_of_capacity_exits_cleanly():
    err_capacity = bot.ServiceError(status=500, code="InternalError", message="Out of host capacity.")
    compute = FakeCompute(behavior={"AD-1": err_capacity, "AD-2": err_capacity})
    disabled = []

    res = bot.run_attempt(
        _base_cfg(),
        compute_client=compute,
        identity_client=FakeIdentity(),
        vnet_client=FakeVnet(),
        notify_fn=lambda *a: None,
        disable_fn=lambda: disabled.append(True) or True,
    )
    assert res["status"] == "out_of_capacity"
    assert compute.attempts == ["AD-1", "AD-2"]
    assert disabled == []


def test_auth_error_returns_fatal_error():
    err_auth = bot.ServiceError(status=401, code="NotAuthenticated", message="Invalid API key")
    compute = FakeCompute(behavior={"AD-1": err_auth})

    res = bot.run_attempt(
        _base_cfg(),
        compute_client=compute,
        identity_client=FakeIdentity(),
        vnet_client=FakeVnet(),
        notify_fn=lambda *a: None,
        disable_fn=lambda: False,
    )
    assert res["status"] == "fatal_error"
    assert compute.attempts == ["AD-1"]


def test_security_url_validation_and_bounds():
    with pytest.raises(ValueError, match="NTFY_TOPIC_URL"):
        bot.validate_config(_base_cfg(ntfy_topic_url="file:///etc/passwd"))

    with pytest.raises(ValueError, match="DISCORD_WEBHOOK_URL"):
        bot.validate_config(_base_cfg(discord_webhook_url="javascript:alert(1)"))

    with pytest.raises(ValueError, match="OCI_OCPUS"):
        bot.validate_config(_base_cfg(ocpus=0, shape_candidates=[(0.0, 12.0)], allow_paid_shape=True))

    with pytest.raises(ValueError, match="OCI_BOOT_VOLUME_GB"):
        bot.validate_config(_base_cfg(boot_volume_gb=10, allow_paid_shape=True))


def test_telegram_error_log_does_not_leak_token(monkeypatch, caplog):
    secret_token = "123456:SUPER_SECRET_BOT_TOKEN_XYZ"

    def boom(url, **kwargs):
        raise RuntimeError(f"Connection failed for {url}")

    monkeypatch.setattr(bot.requests, "post", boom)
    with caplog.at_level("WARNING"):
        bot.send_notifications(_base_cfg(telegram_bot_token=secret_token, telegram_chat_id="999"), "Title", "Body")

    assert secret_token not in caplog.text
    assert "RuntimeError" in caplog.text

