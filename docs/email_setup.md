# Email Setup

Email is optional. It does one job: when someone registers, the site sends a 6-digit code to their
address, and typing it in proves the address is theirs.

- **Without email**, people who register wait in Admin → Users until someone approves them.
- **With email**, they get a code and can sign in straight away. Anyone approved without one can
  confirm their address later, on Edit Player.

Only a confirmed address is sent to UntappedMTG Central, where players use it to log in.

An Admin sets this up in **Admin → Server Settings → Email**. The same steps are on that page.

## Which one to pick

| | Gmail, or another mailbox | Mailtrap |
|---|---|---|
| Good for | Most stores and pods | A store with its own web domain |
| You need | A mailbox that lets apps sign in with a password | A domain you own, and access to its DNS settings |
| Emails come from | That mailbox, such as `mystore@gmail.com` | Your domain, such as `hello@mystore.com` |
| Ready in | A few minutes | Minutes to a day or two, while your domain is checked |
| Limit | About 500 emails a day for a free Gmail account | 150 a day and 4,000 a month on the free plan (December 2026) |

If you're not sure, pick Gmail. You can switch later without affecting anyone's account.

## Gmail

A Gmail account made for the store is better than a personal one: players see its address, and the
site keeps a password that can send email from it.

1. Sign in to that Google account and turn on
   [2-Step Verification](https://myaccount.google.com/signinoptions/two-step-verification).
2. Open [App passwords](https://myaccount.google.com/apppasswords), type a name such as "Store
   site", and create one. Google shows the 16 letters only once, so copy them now. The spaces don't
   matter.
3. In **Admin → Server Settings → Email**, set **Send Email With** to **A mailbox, such as Gmail**,
   then fill in:

   | Field | Value |
   |---|---|
   | Mail Server | `smtp.gmail.com` |
   | Port | `587` |
   | Username | The whole address, such as `mystore@gmail.com` |
   | Password | The app password from step 2 |
   | From Address | Leave empty, to use the username |
   | From Name | Your store's name |

4. Press **Save Email Settings**, then **[send a test](#send-a-test)**.

Google cancels app passwords when you change the account's password. Make a new one and save it here
when you do.

If Google doesn't offer app passwords, 2-Step Verification is off or uses only security keys, the
account is in Advanced Protection, or it belongs to a work or school that doesn't allow them.

## Another mailbox

This works with any email provider that lets apps send with a username and password (SMTP), such as
the mailbox that comes with your website. Look for "SMTP" or "outgoing server" in the provider's
help pages, and fill in the server, port, username and password it gives. Yahoo and iCloud need an
app password, like Gmail.

**Outlook.com and Hotmail don't work.** Microsoft no longer lets other apps sign in to them with a
password.

The site never sends the password over an unencrypted connection. Port 465 is encrypted from the
start, and every other port has to switch to encryption first.

## Mailtrap

[Mailtrap](https://mailtrap.io) sends email for websites. Its menus change now and then; its own
[guide](https://docs.mailtrap.io/getting-started/email-api-smtp) has the latest.

1. Make an account, open **Domains** (or **Sending Domains**) and add your domain, such as
   `mystore.com`.
2. Mailtrap lists DNS records to add. Copy each one's type, name and value into your domain's DNS
   settings, which are usually where you bought the domain.
3. Back in Mailtrap, press **Verify DNS Records**. New records often work within minutes, but can
   take a day or two.
4. Mailtrap then reviews the domain, usually within minutes. It may ask you to fill in a form first.
   You can send to other people once the domain says **Verified**.
5. Open the domain's **Integration** tab, choose **Transactional Stream**, and copy the **API
   token**.
6. In **Admin → Server Settings → Email**, set **Send Email With** to **Mailtrap**, then fill in:

   | Field | Value |
   |---|---|
   | Mailtrap API Key | The API token from step 5 |
   | From Address | Any address at your domain, such as `hello@mystore.com`. It doesn't need a mailbox, but nobody can reply to it without one |
   | From Name | Your store's name |

7. Press **Save Email Settings**, then **[send a test](#send-a-test)**.

Mailtrap's own demo domain can only email the address you signed up with, so players wouldn't get
their codes.

## Send a test

Once email is saved, **Send a Test To** appears on the same page. Send one to yourself and check
that it arrives, that it isn't in spam, and that the sender's name looks right.

| If it says | Try this |
|---|---|
| The mail service refused the username or password | With Gmail, use an app password, not your usual one. Check the username is the whole address |
| There's no mail server with that name | Check the spelling of Mail Server |
| Couldn't reach the mail server | Check the server name and port. If they're right, your hosting company may be blocking email: Linode, DigitalOcean and some others do on new accounts until you ask them to open ports 465 and 587. Mailtrap isn't affected |
| Mailtrap refused the API key | Copy the token again. It has to be allowed to send from your domain, the domain has to say Verified, and From Address has to be on it |
| Nothing, but no email arrives | Look in spam, then check that From Address is one you can send from |

## Setting it in `.env` instead

Docker hosts can put the same settings in `.env`; `.env.example` lists them. A line set there wins
over what's saved in Admin, so use one or the other. Run `docker compose up -d` after changing it.
