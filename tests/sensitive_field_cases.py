"""Export and marker-guard cases, independent of the production classifier."""

SECRET_NAMES = (
    "webhook_secret", "bot_token", "signing_key", "api_keys",
    "connection_string", "connectionString", "passphrase", "apikey", "apiKey",
    "privateKey", "passwd", "pwd", "dsn", "secret", "token", "password",
    "api_key", "private_key", "connection", "privatekey", "connectionstring",
    "api-key", "private-key", "ssh-key", "access-key", "x-api-key",
    "accessKey", "accessKeyId", "access_key", "auth", "authorization",
    "auth_header", "basic_auth", "bearer", "jwt", "cookie", "session",
    "session_id", "session_token", "session_cookie", "credential", "credentials",
    "pem", "cert", "cert_pem", "key_pem", "signing_pem", "key",
    "api.key", "private key", "Authorization", "ACCESS_KEY_ID", "SSHKey",
    "public_key_secret", "token_count_password",
    "apiKey2", "password2", "db_password1", "apikeys", "secrets", "passwords",
    "clientsecret", "accesstoken", "refreshtoken", "secretkey", "accesskey", "sessionid",
    "secretaccesskey", "awssecretaccesskey", "apikeyid", "xapikey",
    "googleapikey", "censusapikey", "privatekeypem", "privatekeyid",
    "secretkeyid", "clientsecretkey", "secretvalue", "tokenvalue", "passwordhash",
    # Clearly-secret value types added to the name floor (#2011 item 4):
    # single tokens and adjacent pairs, with tokenisation variants.
    "passcode", "user_passcode", "mnemonic", "otp", "login_otp", "otp2",
    "totp", "hotp", "cvv", "card_cvv", "cvv2", "cvc",
    "seed_phrase", "seedPhrase", "recovery_phrase", "recoveryPhrase",
    "recovery_code", "recoveryCode", "backup_code", "backupCode",
)

PUBLIC_NAMES = (
    "token_count", "max_tokens", "tokenizer", "password_policy",
    "password_min_length", "primary_key", "foreign_key", "secretary", "dsn_count",
    "public_key", "partition_key", "sort_key", "cache_key", "idempotency_key",
    "token_type", "keyboard", "monkey", "keys_count", "api_version",
    "token_version", "password_length", "min_tokens", "primaryKey", "public-key",
    "token.count", "password policy",
    "author", "turkey", "hockey",
    "secretariat", "tokenized",
    # Ordinary neighbours of the #2011 item-4 additions — must NOT be flagged:
    # substring/over-match guards, bare ambiguous tokens, and metadata.
    "options", "opts", "snapshot_opts", "output",
    "recovery_email", "backup_path", "seed_value",
    "otp_count", "passcode_length", "backup_code_count",
)
