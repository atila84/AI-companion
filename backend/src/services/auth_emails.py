"""The emails the account system sends (S6.2): plain text, short, and never containing a password."""

PRODUCT = "AI Companion"


def reset_link_email(link: str, minutes: int) -> tuple[str, str]:
    """The email carrying a password-reset link. Returns `(subject, body)`."""
    return (
        f"Reset your {PRODUCT} password",
        "Someone (hopefully you) asked to reset the password for this account.\n\n"
        f"To choose a new password, open this link within {minutes} minutes. It works once:\n\n"
        f"{link}\n\n"
        "If you did not ask for this, you can ignore this email: nothing changes unless the link is used, "
        "and your password stays as it is.",
    )


def verify_email_email(link: str, hours: int) -> tuple[str, str]:
    """The email carrying an address-verification link. Returns `(subject, body)`."""
    return (
        f"Confirm your {PRODUCT} email address",
        "Welcome! Please confirm that this is your email address by opening this link within "
        f"{hours} hours:\n\n{link}\n\n"
        "Until you do, some things (such as subscribing) are switched off. "
        "If you did not create an account, you can ignore this email.",
    )


def google_only_email() -> tuple[str, str]:
    """Sent when a reset is requested for an account that signs in with Google and so has no password to reset."""
    return (
        f"About your {PRODUCT} account",
        "Someone (hopefully you) asked to reset the password for this account.\n\n"
        "This account signs in with Google, so it has no password to reset. Use \"Sign in with Google\" instead.\n\n"
        "If you did not ask for this, you can ignore this email.",
    )


def password_changed_email() -> tuple[str, str]:
    """Sent after a password is reset or changed, so an unexpected change is noticed straight away."""
    return (
        f"Your {PRODUCT} password was changed",
        "The password for your account was just changed, and every other device was signed out.\n\n"
        "If this was you, there is nothing to do. If it was not, reset your password straight away using "
        "\"Forgot password?\" on the sign-in page, and tell us.",
    )
