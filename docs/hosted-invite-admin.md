# Hosted invitation administrator
The feature applies only to the hosted FastAPI/PostgreSQL app, not the owner-only Sites app. The normal account UI cannot promote an account, and passing a deployment's preview gate does not make an account an administrator.

1. Verify the operator's existing account and obtain the immutable `owner_id` in that account's authenticated `GET /api/v1/auth/session` response. In the web service environment, set `WEALTHLENS_HOSTED_INVITE_ADMIN_ACCOUNT_ID` to that exact UUID, then restart/redeploy. Do not use an email address, and do not use an unclaimed/test invite to provision a real operator. This is server-only configuration.
2. Sign in as the operator and open Account settings → Admin · Issue an invitation code. Enter the intended recipient's email and re-enter your account password.
3. Verify the recipient independently and deliver the code privately. The recipient opens the hosted site, chooses Use invitation code and sets their own password. The account email is the address selected by the operator, not a second input at redemption. The code is a bearer credential, not an email verification service. A private deployment gate, if in use, is separate.
4. Clear the environment variable and restart/redeploy to remove web issuance. Rotation/revocation of the privileged account is through server configuration; previously issued codes still expire normally. If a code is lost, explicitly reissue to replace it or ask a deployment operator to revoke it.

Missing or invalid configuration disables issuance by default. The POST requires a valid matching account session, current password, same-origin JSON, and at most five attempts per 15 minutes per administrator account. The server stores only the existing one-way digest, normalized recipient address, purpose, and expiry; the clear code is only in the no-store issuance response. No automatic email is sent. Existing accounts cannot be reinvited or have passwords reset through the web issuance UI. There is no migration or change to regular account/workspace permissions.

## Change the sign-in email for an existing account

Run the hosted database migration before deploying the email-change endpoints.
This flow does not add an email service and cannot directly change another user's email:

1. From the same Admin panel, choose **Email change code**, enter the current sign-in address and the desired new address, and re-enter your administrator password.
2. Send the one-time 30-minute code to **only the new email address entered**, not to the old address or a shared chat; this manual delivery is the email-possession check. Issuing a replacement for the same account invalidates the previous code.
3. The account holder signs in using the old address, saves any drafts, and uses **Account settings → Change sign-in email** with the received code and current account password.
4. They sign in with the new address and same password. The account UUID, administrator configuration (if applicable), and data stay unchanged. All earlier sessions and stale invitation/recovery codes for the affected addresses are revoked.

The code table stores a digest, source/target addresses, UUID and expiry, not a plaintext code; the maintenance cleanup removes expired rows.
