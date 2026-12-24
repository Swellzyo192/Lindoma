"""Compatibility entry point for source and existing portable launchers."""

from lindoma.core.setup_twitch import (
    SCOPES,
    default_env_path,
    main,
    merge_env_text,
    resolve_client_id,
    run_setup,
    vt_key,
    write_env_atomic,
)

__all__ = [
    "SCOPES",
    "default_env_path",
    "main",
    "merge_env_text",
    "resolve_client_id",
    "run_setup",
    "vt_key",
    "write_env_atomic",
]


if __name__ == "__main__":
    raise SystemExit(main())
