from fastapi import APIRouter

from api.repository import effective_config, load_snapshot, update_setting
from api.schemas import SettingsOut

router = APIRouter(tags=["settings"])


@router.get("/settings", response_model=SettingsOut)
def get_settings() -> SettingsOut:
    snapshot = load_snapshot()
    return SettingsOut(settings=effective_config(snapshot).as_settings_dict(), source=str(snapshot.get("source", "empty")))


@router.put("/settings", response_model=SettingsOut)
def put_settings(values: dict[str, str]) -> SettingsOut:
    for key, value in values.items():
        update_setting(key, str(value))
    snapshot = load_snapshot()
    return SettingsOut(settings=effective_config(snapshot).as_settings_dict(), source=str(snapshot.get("source", "empty")))
