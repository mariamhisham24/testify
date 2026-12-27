"""Production guards: interrupted scans, retention, config refusal.

These cover the restart-shaped failures a single-VM beta actually
hits: a container restart mid-scan must not leave a scan "running"
forever or keep the user's credit, old artifacts must not fill the
disk, and production must refuse development secrets/origins.
"""

import os
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@compiles(JSONB, "sqlite")
def _jsonb_as_json(_type, _compiler, **_kw):
    return "JSON"


from app.config import Settings  # noqa: E402
from app.db.database import Base  # noqa: E402
from app.db.models import Bug, Domain, Scan, User  # noqa: E402
from app.retention import cleanup_old_artifacts  # noqa: E402
from app.scans import service as scans_service  # noqa: E402


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine, tables=[User.__table__, Domain.__table__, Scan.__table__, Bug.__table__]
    )
    session = sessionmaker(bind=engine, autoflush=False)()
    user = User(
        email="owner@example.com",
        full_name="Owner",
        password_hash="x",
        plan="free",
        credits_remaining=2,
    )
    session.add(user)
    session.commit()
    session.user_id = user.id  # convenience for tests
    yield session
    session.close()


def _scan(db, status, *, credit_charged=True):
    scan = Scan(
        user_id=db.user_id,
        target_url="https://example.com/",
        mode="safe_live",
        status=status,
        checks_config={"credit_charged": credit_charged},
        trace_logs=[],
    )
    db.add(scan)
    db.commit()
    return scan


def test_interrupted_scans_fail_and_refund_once(db):
    queued = _scan(db, "queued")
    running = _scan(db, "running")
    demo = _scan(db, "running", credit_charged=False)
    completed = _scan(db, "completed")

    assert scans_service.fail_interrupted_scans(db) == 3

    for scan in (queued, running, demo):
        db.refresh(scan)
        assert scan.status == "failed"
        assert scan.completed_at is not None
        assert "interrupted" in (scan.summary_verdict or "")
    db.refresh(completed)
    assert completed.status == "completed"

    user = db.get(User, db.user_id)
    # Two charged scans refunded; the free demo scan gains nothing.
    assert user.credits_remaining == 4

    # Idempotent: a second startup sweep finds nothing and the
    # refund-once claim prevents any double refund.
    assert scans_service.fail_interrupted_scans(db) == 0
    db.refresh(user)
    assert user.credits_remaining == 4


def _age(path, *, days=0, hours=0):
    old = time.time() - days * 86400 - hours * 3600
    os.utime(path, (old, old))


def test_retention_sweep_removes_only_old_artifacts(tmp_path):
    scan_root = tmp_path / "scans"
    live_root = scan_root / "live"
    outbox = tmp_path / "outbox"
    for folder in (scan_root, live_root, outbox):
        folder.mkdir(parents=True)

    old_scan = scan_root / "11111111-1111-1111-1111-111111111111"
    new_scan = scan_root / "22222222-2222-2222-2222-222222222222"
    odd_dir = scan_root / "not a scan dir!"
    old_live = live_root / "33333333-3333-3333-3333-333333333333"
    new_live = live_root / "44444444-4444-4444-4444-444444444444"
    for folder in (old_scan, new_scan, odd_dir, old_live, new_live):
        folder.mkdir()
        (folder / "frame.png").write_bytes(b"x")
    old_mail = outbox / "old.json"
    new_mail = outbox / "new.json"
    keep_file = outbox / "keep.txt"
    for file in (old_mail, new_mail, keep_file):
        file.write_text("{}")

    _age(old_scan, days=31)
    _age(odd_dir, days=90)
    _age(old_live, hours=25)
    _age(old_mail, days=31)
    _age(keep_file, days=90)

    cfg = Settings(
        _env_file=None,
        ENVIRONMENT="test",
        SCAN_STORAGE_DIR=str(scan_root),
        EMAIL_OUTBOX_DIR=str(outbox),
        ARTIFACT_RETENTION_DAYS=30,
        LIVE_FRAME_RETENTION_HOURS=24,
    )
    counts = cleanup_old_artifacts(
        cfg, now=datetime.now(timezone.utc) + timedelta(minutes=1)
    )

    assert counts == {
        "scan_artifact_dirs": 1,
        "report_cache_dirs": 0,
        "live_frame_dirs": 1,
        "outbox_files": 1,
    }
    assert not old_scan.exists() and not old_live.exists() and not old_mail.exists()
    # Fresh artifacts, non-scan-shaped dirs, and non-JSON files survive.
    assert new_scan.exists() and new_live.exists()
    assert odd_dir.exists() and new_mail.exists() and keep_file.exists()


def _prod_settings(**overrides):
    base = dict(
        _env_file=None,
        ENVIRONMENT="production",
        DATABASE_URL="postgresql://user:pass@host/db?sslmode=require",
        JWT_SECRET="x" * 48,
        CORS_ORIGINS="https://testify.example.com",
        FRONTEND_URL="https://testify.example.com",
        EMAIL_BACKEND="brevo",
        BREVO_API_KEY="placeholder-not-a-real-key",
        EMAIL_FROM="sender@example.com",
        ALLOW_LOCAL_TARGETS=False,
        CREDENTIALS_ENCRYPTION_KEY="test-encryption-key-present",
    )
    base.update(overrides)
    return Settings(**base)


def test_production_config_accepts_real_values():
    cfg = _prod_settings()
    assert cfg.is_production


@pytest.mark.parametrize(
    "overrides",
    [
        {"JWT_SECRET": "dev-secret-change-me"},
        {"JWT_SECRET": "short"},
        {"FRONTEND_URL": "http://localhost:3000"},
        {"CORS_ORIGINS": "http://localhost:3000"},
        {"ALLOW_LOCAL_TARGETS": True},
        {"EMAIL_BACKEND": "outbox"},
        {"BREVO_API_KEY": ""},
        {"CREDENTIALS_ENCRYPTION_KEY": ""},
        {"DATABASE_URL": ""},
    ],
)
def test_production_config_refuses_unsafe_values(overrides):
    with pytest.raises(ValueError):
        _prod_settings(**overrides)
