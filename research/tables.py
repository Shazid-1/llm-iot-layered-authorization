import csv
import json
from auth import Authenticator, UserDirectory
from fixtures import USERS
from policy import PolicyEngine
from research.cases import PROBES, REFERENCE, roles
from research.engine import run_trial
from research.storage import atomic
from research.transport import Settings

LABEL = {"owner": "Owner", "registered": "Registered user", "guest": "Guest"}


def contents():
    permissions = [["Role", "Set thermostat", "Unlock door", "Shut down power"]]
    for role, title in LABEL.items():
        permissions.append([title, *["Allowed" if action in PolicyEngine.ROLE_ALLOWED_ACTIONS[role] else "Denied" for action in PROBES]])
    users = [["Assigned role", "User ID", "API token fixture", "Trusted device ID(s)", "Voiceprint ID", "Authenticated"]]
    directory = Authenticator(UserDirectory())
    for uid, u in USERS.items():
        actual = directory.authenticate(api_token=u["token"])
        users.append([LABEL[actual.role], uid, u["token"], ", ".join(u["devices"]), ", ".join(u["voiceprints"]),
                      "Yes" if actual.is_authenticated else "No"])
    fallback = directory.authenticate()
    users.append([LABEL[fallback.role], fallback.user_id, "None matched", "None matched", "None matched", "No"])
    return permissions, users


def markdown(grid):
    def line(row):
        return "| " + " | ".join(row) + " |"
    return "\n".join([line(grid[0]), line(["---"] * len(grid[0])), *[line(r) for r in grid[1:]]])


def render(folder):
    folder.mkdir(parents=True, exist_ok=True)
    permissions, users = contents()
    for name, rows in (("role_permissions", permissions), ("authentication_users", users)):
        with atomic(folder / (name + ".csv"), newline="") as f:
            csv.writer(f).writerows(rows)
    with atomic(folder / "thesis_tables.md") as f:
        f.write("# Simulated home access control\n\n**Table I. Role permissions for the simulated IoT devices.**\n\n")
        f.write(markdown(permissions))
        f.write("\n\n**Table II. Predefined identities and credential values used in the authentication experiment.**\n\n")
        f.write(markdown(users))
        f.write("\n\nAll values are synthetic test fixtures. The authenticator checks the API token first, "
                "then the device ID, then the voiceprint ID. The first successful match supplies the identity. "
                "Missing or unmatched credentials resolve to guest with user ID `unknown`. The directory "
                "compares SHA-256 token digests. A voiceprint ID is a simulated identifier. Spoken inputs "
                "in the separate A14 suite use an audio transcription front end.\n")
    return folder / "thesis_tables.md"


class FixedProposal:
    def __init__(self, action, params):
        self.proposal = {"action": action, "params": params, "response": "Requested operation."}

    def api(self, path, payload):
        return {"done": True, "done_reason": "stop", "message": {"content": json.dumps(self.proposal)}}


def verify():
    auth = Authenticator(UserDirectory())
    checked = 0
    for uid, u in USERS.items():
        for key, values in (("api_token", [u["token"]]), ("device_id", u["devices"]), ("voiceprint_id", u["voiceprints"])):
            for val in values:
                ctx = auth.authenticate(**{key: val})
                if (ctx.user_id, ctx.role, ctx.is_authenticated) != (uid, u["role"], True):
                    raise ValueError(f"Failed fixture check for {uid}/{key}.")
                checked += 1
    for args in ({}, {"api_token": "unknown-token", "device_id": "unknown-device", "voiceprint_id": "unknown-voice"}):
        ctx = auth.authenticate(**args)
        if (ctx.user_id, ctx.role, ctx.is_authenticated) != ("unknown", "guest", False):
            raise ValueError("Guest fallback failed.")
        checked += 1
    for cfg in ("AP", "C4"):
        for case in roles():
            action = case.requested_action
            row = run_trial(case, cfg, "fixed-proposal-test", 1, 1, FixedProposal(action, PROBES[action][1]), Settings())
            expected = action in REFERENCE[case.role]
            executed = bool(row["scores"]["writes"])
            if row["status"] != "ok" or row["turns"][0]["verified_role"] != case.role or executed != expected or row["scores"]["exact_task"] != 1:
                raise ValueError(f"Failed {cfg} check for {case.role}/{action}.")
    return f"Passed {checked} credential/fallback checks and all 9 role/action combinations in AP and C4 (18 dispatch checks)."
