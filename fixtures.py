USERS = {
    "alice_owner": {"role": "owner", "token": "OWNER_TOKEN_123",
                    "devices": ("owner_phone_01", "owner_laptop_01"), "voiceprints": ("vp_owner_alice",)},
    "bob_registered": {"role": "registered", "token": "REG_TOKEN_456",
                       "devices": ("bob_phone_01",), "voiceprints": ("vp_bob",)},
}
# A guest is the fallback for every request with no matching credential.
BY_ROLE = {u["role"]: u for u in USERS.values()}
