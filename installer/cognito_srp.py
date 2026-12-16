"""Cognito USER_SRP_AUTH for the smoke test.

The production app client allows only ALLOW_USER_SRP_AUTH and
ALLOW_REFRESH_TOKEN_AUTH. This is the warrant / pycognito password-verifier
flow: the client proves the password and the password itself is not sent.
The app client has no secret, so there is no SECRET_HASH.
"""
import base64
import binascii
import datetime
import hashlib
import hmac
import os

# RFC 3526 3072-bit group 15, the group Cognito's SRP uses.
_N_HEX = (
    "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD1"
    "29024E088A67CC74020BBEA63B139B22514A08798E3404DD"
    "EF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245"
    "E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED"
    "EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3D"
    "C2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F"
    "83655D23DCA3AD961C62F356208552BB9ED529077096966D"
    "670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B"
    "E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9"
    "DE2BCBF6955817183995497CEA956AE515D2261898FA0510"
    "15728E5A8AAAC42DAD33170D04507A33A85521ABDF1CBA64"
    "ECFB850458DBEF0A8AEA71575D060C7DB3970F85A6E1E4C7"
    "ABF5AE8CDB0933D71E8C94E04A25619DCEE3D2261AD2EE6B"
    "F12FFA06D98A0864D87602733EC86A64521F2B18177B200C"
    "BBE117577A615D6C770988C0BAD946E208E24FA074E5AB31"
    "43DB5BFCE0FD108E4B82D120A93AD2CAFFFFFFFFFFFFFFFF"
)
_G_HEX = "2"
_INFO_BITS = b"Caldera Derived Key"
_WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class SrpAuthError(Exception):
    """A challenge the smoke test does not complete, or a pool id it cannot use."""

    def __init__(self, code, message):
        super().__init__(message)
        self.response = {"Error": {"Code": code, "Message": message}}


def _hash_sha256(buf):
    value = hashlib.sha256(buf).hexdigest()
    return (64 - len(value)) * "0" + value


def _hex_hash(hex_string):
    return _hash_sha256(bytearray.fromhex(hex_string))


def _hex_to_long(hex_string):
    return int(hex_string, 16)


def _long_to_hex(number):
    return f"{number:x}"


def _pad_hex(number):
    text = number if isinstance(number, str) else _long_to_hex(number)
    if len(text) % 2 == 1:
        text = "0" + text
    elif text[0] in "89ABCDEFabcdef":
        text = "00" + text
    return text


def _compute_hkdf(ikm, salt):
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    derived = hmac.new(prk, _INFO_BITS + bytes([1]), hashlib.sha256).digest()
    return derived[:16]


def _calculate_u(big_a, big_b):
    return _hex_to_long(_hex_hash(_pad_hex(big_a) + _pad_hex(big_b)))


def _pool_name(pool_id):
    parts = (pool_id or "").split("_")
    if len(parts) < 2 or not parts[1]:
        raise SrpAuthError(
            "InvalidUserPoolId",
            "SMOKE_USER_POOL_ID must look like us-east-1_Example. SRP mixes that id into the password proof.",
        )
    return parts[1]


def format_timestamp(moment):
    """English UTC timestamp Cognito covers with the password signature.

    The shape is the Java pattern EEE MMM d HH:mm:ss z yyyy. The day is not zero padded.
    """
    if moment.tzinfo is not None:
        moment = moment.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return (
        f"{_WEEKDAYS[moment.weekday()]} {_MONTHS[moment.month - 1]} {moment.day} "
        f"{moment.hour:02d}:{moment.minute:02d}:{moment.second:02d} UTC {moment.year}"
    )


class AwsSrp:
    def __init__(self, username, password, pool_id, client_id, client, small_a=None, now=None):
        self.username = username
        self.password = password
        self.pool_id = pool_id
        self.client_id = client_id
        self.client = client
        self.pool_name = _pool_name(pool_id)
        self.big_n = _hex_to_long(_N_HEX)
        self.val_g = _hex_to_long(_G_HEX)
        self.val_k = _hex_to_long(_hex_hash("00" + _N_HEX + "0" + _G_HEX))
        if small_a is None:
            random_long = _hex_to_long(binascii.hexlify(os.urandom(128)))
            small_a = random_long % self.big_n
        self.small_a_value = small_a
        self.large_a_value = pow(self.val_g, self.small_a_value, self.big_n)
        if self.large_a_value % self.big_n == 0:
            raise SrpAuthError("SrpSafetyCheck", "SRP value A failed the safety check. Retry the smoke test.")
        self.now = now or datetime.datetime.now(datetime.timezone.utc)

    def _authentication_key(self, user_id_for_srp, server_b, salt):
        u_value = _calculate_u(self.large_a_value, server_b)
        if u_value == 0:
            raise SrpAuthError("SrpSafetyCheck", "SRP value U was zero. Retry the smoke test.")
        username_password = f"{self.pool_name}{user_id_for_srp}:{self.password}"
        username_password_hash = _hash_sha256(username_password.encode("utf-8"))
        x_value = _hex_to_long(_hex_hash(_pad_hex(salt) + username_password_hash))
        g_mod_pow_xn = pow(self.val_g, x_value, self.big_n)
        int_value2 = server_b - self.val_k * g_mod_pow_xn
        s_value = pow(int_value2, self.small_a_value + u_value * x_value, self.big_n)
        return _compute_hkdf(
            bytearray.fromhex(_pad_hex(s_value)),
            bytearray.fromhex(_pad_hex(u_value)),
        )

    def _password_claim(self, challenge_parameters):
        user_id_for_srp = challenge_parameters["USER_ID_FOR_SRP"]
        internal_username = challenge_parameters.get("USERNAME", self.username)
        timestamp = format_timestamp(self.now)
        hkdf = self._authentication_key(
            user_id_for_srp,
            _hex_to_long(challenge_parameters["SRP_B"]),
            _hex_to_long(challenge_parameters["SALT"]),
        )
        secret_block = challenge_parameters["SECRET_BLOCK"]
        secret_bytes = base64.standard_b64decode(secret_block)
        message = (
            self.pool_name.encode("utf-8")
            + user_id_for_srp.encode("utf-8")
            + secret_bytes
            + timestamp.encode("utf-8")
        )
        signature = base64.standard_b64encode(
            hmac.new(hkdf, message, hashlib.sha256).digest()
        ).decode("utf-8")
        return {
            "TIMESTAMP": timestamp,
            "USERNAME": internal_username,
            "PASSWORD_CLAIM_SECRET_BLOCK": secret_block,
            "PASSWORD_CLAIM_SIGNATURE": signature,
        }

    def authenticate(self):
        auth_params = {"USERNAME": self.username, "SRP_A": _long_to_hex(self.large_a_value)}
        started = self.client.initiate_auth(
            AuthFlow="USER_SRP_AUTH",
            AuthParameters=auth_params,
            ClientId=self.client_id,
        )
        challenge_name = started.get("ChallengeName", "")
        if challenge_name != "PASSWORD_VERIFIER":
            raise SrpAuthError(
                challenge_name or "UnexpectedChallenge",
                f"Cognito returned {challenge_name or 'no challenge'}. The smoke test completes SRP password auth only.",
            )
        claim = self._password_claim(started["ChallengeParameters"])
        finished = self.client.respond_to_auth_challenge(
            ClientId=self.client_id,
            ChallengeName="PASSWORD_VERIFIER",
            ChallengeResponses=claim,
        )
        follow_up = finished.get("ChallengeName") or ""
        if follow_up:
            raise SrpAuthError(
                follow_up,
                f"Cognito returned {follow_up} after SRP. Set a permanent password on the smoke user and turn off MFA for that user.",
            )
        return finished.get("AuthenticationResult", {}).get("IdToken", "")
