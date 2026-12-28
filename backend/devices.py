"""The signed-in user's own devices: add one, list them, remove one.

Adding a device makes an API key that belongs to the user. The device sends the key with
every event, and that is how the server knows whose reading it is.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

import accounts
import auth
import db

router = APIRouter(prefix="/devices", include_in_schema=False)


def require_user(request: Request) -> dict:
    if not accounts.ENABLED:
        raise HTTPException(status_code=404, detail="Not Found")
    user = accounts.current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in first")
    return user


class NewDevice(BaseModel):
    device_id: str


@router.get("")
def list_devices(user: dict = Depends(require_user)):
    return db.list_user_keys(user["id"])


@router.post("", status_code=201)
def add_device(body: NewDevice, user: dict = Depends(require_user)):
    """Returns the device's key. This is the only time it can be seen."""
    try:
        device_id = auth.clean_device_id(body.device_id)
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err))
    if any(key["device_id"] == device_id for key in db.list_user_keys(user["id"])):
        raise HTTPException(status_code=409, detail=f"You already have a device called {device_id}. "
                                                    "Remove it first if you need a new key.")
    return auth.issue_key(device_id, user["id"])


@router.delete("/{key_id}", status_code=204)
def remove_device(key_id: int, user: dict = Depends(require_user)):
    """The device's key stops working. Its past readings are kept."""
    if db.revoke_key(key_id, user["id"]) is None:
        raise HTTPException(status_code=404, detail="You have no such device")
