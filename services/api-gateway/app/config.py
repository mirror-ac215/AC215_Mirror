from __future__ import annotations

from functools import lru_cache
from ipaddress import ip_network

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration supplied through environment variables."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "mirror-api-gateway"
    log_level: str = "INFO"

    # Where the other services live. The defaults are the docker-compose service
    # names: inside the compose network, containers find each other by name
    cv_service_url: str = "http://cv-service:8001"
    llm_service_url: str = "http://llm-service:8002"
    db_host: str = "db"
    db_port: int = 5432
    # Compose must supply the real database identity. An empty default prevents
    # accidental fallback to a shared/default credential outside Compose.
    database_url: str = Field(min_length=1)
    dependency_timeout_s: float = 2.0
    # The mock service echoes this identity; production can configure its model
    # independently from the HTTP deadline.
    llm_model: str = "mirror-persona-v1"
    llm_timeout_s: float = 30.0

    # JWT signing material is runtime-only and required outside test configuration.
    jwt_signing_key: str = Field(min_length=32)
    jwt_expires_minutes: int = Field(default=30, ge=1, le=60)

    # Production pins Caddy to this address in its dedicated proxy network.
    # The /32 trusts only that proxy, never arbitrary direct-client XFF headers.
    trusted_proxy_ips: list[str] = ["172.30.0.2/32"]

    # Biggest camera frame we accept. The frontend sends small downscaled JPEGs
    # (tens of KB), so 1 MB is generous; anything larger is rejected with 413.
    max_frame_bytes: int = 1_000_000

    # Browser origins allowed to call the gateway (frontend dev server and container).
    cors_origins: list[str] = ["http://localhost:3000", "http://localhost:8080"]

    # Text-emotion module (M3-05). Model chosen in M2-11 (D-003 in docs/decisions.md).
    # Pinned to an immutable Hugging Face commit: a rebuild always loads the same weights.
    # Change it only on purpose (see "Model pin" in README.md), never back to "main".
    text_emotion_model: str = "j-hartmann/emotion-english-distilroberta-base"
    text_emotion_revision: str = "0e1cd914e3d46199ed785853e12b57304e04178b"
    # Longer messages are cut before scoring (the API allows up to 4000 characters).
    text_emotion_max_chars: int = 2000

    # Fusion check-in cooldown (D-004 update, M4-17): after Mirror checks in about a face/words
    # disagreement, it may check in again at the earliest this many turns later. At least 2, so
    # never on back-to-back turns. 5 is a judgement call until the M4-09 evaluation can tune it.
    fusion_checkin_cooldown_turns: int = Field(default=5, ge=2)

    # Long-session wellbeing (M4-16): suggest a break once after this many minutes, and give the
    # clinician a non-urgent review flag after the second. Placeholders until the team agrees times.
    wellbeing_break_after_min: float = Field(default=120, gt=0, allow_inf_nan=False)
    wellbeing_flag_after_min: float = Field(default=180, gt=0, allow_inf_nan=False)
    # The clinician-visible long-session flag is off until the team records agreed thresholds,
    # patient notice, retention and clinician workflow (PR #120 review). The break suggestion is
    # patient-only and stays on.
    wellbeing_flag_enabled: bool = False

    # Second safety layer (M4-15): crisis by meaning (app/crisis_meaning.py).
    # The historical must-fire corpus is promoted into active controls. Any future
    # model or example change needs a newly authored independent evaluation corpus;
    # do not treat the promoted phrases as generalisation evidence.
    crisis_meaning_enabled: bool = True
    # all-MiniLM-L6-v2 was tried first: it could not separate crisis from everyday
    # sentences (calibration, Nov 14). all-mpnet-base-v2 is larger (~420 MB) and stronger.
    crisis_meaning_model: str = "sentence-transformers/all-mpnet-base-v2"
    crisis_meaning_revision: str = "e8c3b32edf5434bc2275fc9bab85f82640a19130"
    crisis_meaning_threshold: float = Field(default=0.56, ge=-1, le=1)
    crisis_meaning_margin: float = Field(default=0.00, ge=0, le=2)

    # Smoothing and gating of the camera signal (M3-04). Each cv-service frame
    # result is noisy, so the gateway averages the recent ones and decides
    # whether the reading is steady enough to use.
    # Provisional (experimental) thresholds: chosen with a sweep on held-out Aff-Wild2 video
    # (scripts/gate_sweep.py, see the README) using cv-vit-b16-v4, the served model.
    # Re-run the sweep when the served model changes or our own labelled sessions
    # (M3-20) are ready. Out-of-range values are rejected at startup.
    # allow_inf_nan=False: an infinite window would keep stale frames forever.
    # Only frames from the last N seconds count.
    gate_window_s: float = Field(default=10.0, gt=0, allow_inf_nan=False)
    gate_min_frames: int = Field(default=3, ge=1)  # fewer frames with a face -> "dropped"
    gate_min_face_ratio: float = Field(default=0.5, ge=0, le=1)  # face in under half -> "dropped"
    # Averaged top emotion must reach this.
    gate_min_top_prob: float = Field(default=0.45, ge=0, le=1)
    gate_min_margin: float = Field(default=0.05, ge=0, le=1)  # ...and lead the second by this much
    # ...and be top in this share of frames.
    gate_min_stability: float = Field(default=0.50, ge=0, le=1)
    gate_max_frames: int = Field(default=30, ge=1)  # cap per session (about 30-60 s of frames)

    @model_validator(mode="after")
    def _window_can_hold_enough_frames(self) -> Settings:
        # A window smaller than the minimum would report "dropped" forever.
        if self.gate_max_frames < self.gate_min_frames:
            raise ValueError("gate_max_frames must be at least gate_min_frames")
        # The flag marks a longer session than the break suggestion, never a shorter one.
        if self.wellbeing_flag_after_min < self.wellbeing_break_after_min:
            raise ValueError("wellbeing_flag_after_min must be at least wellbeing_break_after_min")
        for proxy in self.trusted_proxy_ips:
            try:
                ip_network(proxy, strict=False)
            except ValueError as error:
                raise ValueError("trusted_proxy_ips must contain IP networks") from error
        return self


@lru_cache
def get_settings() -> Settings:
    """Build one immutable runtime configuration object from environment variables."""
    return Settings()
