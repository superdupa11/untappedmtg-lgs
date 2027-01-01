# Set Up on a Computer in Your Store or at Home

Run your own UntappedMTG LGS site on a Windows PC, Mac or Linux computer you already have. Phones and
tablets open it over your Wi-Fi. You don't need a domain name or a rented server.

This works well when people use the site where they play. If you want players to open it from
anywhere, see [Using it away from the store](#using-it-away-from-the-store) before you start.

## What you need

- **A computer that stays on** while people play. The site is down when it's off or asleep.
  - **Windows:** Windows 10 (22H2) or 11, 64-bit, with 8 GB of memory.
  - **Mac:** one of the three newest versions of macOS, with 8 GB of memory. The app is built for
    Intel chips, so a Mac with an M-series chip runs it more slowly, through emulation.
  - **Linux:** a 64-bit Intel or AMD computer with at least 2 GB of memory. A Raspberry Pi won't work.
- About 10 GB of free disk space, and an internet connection for card data and pictures.
- A network cable, if you can. It's steadier than Wi-Fi.

Everything here is free. Docker Desktop, for Windows and Mac, is free for personal use and for
businesses with fewer than 250 employees and less than $10 million in yearly revenue.

You'll type some commands. On **Windows**, open **PowerShell** from the Start menu (not Command
Prompt). On a **Mac**, open **Terminal**. The commands are the same on every system unless it says
otherwise.

## 1. Install Docker and Git

Docker runs the site. Git downloads it, and later its updates.

**Windows**

1. Install [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) with the
   options it suggests, and restart if it asks.
2. Install [Git](https://git-scm.com/download/win) with the options it suggests.
3. Open Docker Desktop and accept its terms. You can skip making an account.

**Mac**

1. Install [Docker Desktop](https://docs.docker.com/desktop/setup/install/mac-install/). Pick the
   download for your chip: Apple menu → **About This Mac** shows which one you have.
2. Open Docker Desktop and accept its terms. You can skip making an account.
3. With an M-series chip, open Docker Desktop's **Settings → General** and turn on **Use Rosetta for
   x86_64/amd64 emulation on Apple Silicon**, if it's there.
4. In Terminal, run `git --version`. If Git isn't installed, your Mac offers to install it.

**Linux** (Ubuntu or Debian)

```bash
sudo apt-get update && sudo apt-get install -y git curl
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
```

Sign out and back in afterwards.

**Check it:** open a new PowerShell or Terminal window and run `docker compose version`. It should
print a version number.

## 2. Download the site

```
cd ~
git clone https://github.com/superdupa11/untappedmtg-lgs.git
cd untappedmtg-lgs
```

This makes an `untappedmtg-lgs` folder in your home folder. **Run every command below from inside
it.** When you open a new window later, run `cd ~/untappedmtg-lgs` first.

## 3. Make the settings file

Change `America/Chicago` to
[your time zone's name](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones), then run:

```
docker run --rm --platform linux/amd64 -v "${PWD}:/store" -w /store --entrypoint python3 brianjwalz/untappedmtg-lgs app/Dev_Tools/generate_secrets.py --write-env America/Chicago
```

It makes a file named `.env` with your time zone and new random passwords. You don't need to
remember them, but **keep the file, and don't share it**: the site can't open its database without it.

## 4. Start the site

```
docker compose up -d
```

The first start takes a few minutes. Then run `docker compose ps`. `mtgtracker-app` and
`mtgtracker-db` should say **healthy**. If the app says "starting", wait a minute and look again.

## 5. Make your admin account

1. Get the setup code. It's in a box near the top of what this prints:

   ```
   docker compose logs app
   ```

   The code changes each time the site restarts. If you see more than one, use the last.
2. On the same computer, open <http://localhost:8080>.
3. Enter the setup code, and pick a username and password. This first account is the Admin.
4. Sign in.

## 6. Add a game format

A new site has no game formats, and recording a game needs one. On the computer, not a phone:

1. Open **Admin → Layout Builder**. This is how the seats are arranged on a tablet.
2. Under **Load template**, pick **4-Player FFA**. Type a name, such as "Four Players", and press
   **Save Layout**, then **Save Layout** again.
3. Open **Admin → Game Formats** and press **+ New Format**. For Commander:

   | Field | Value |
   |---|---|
   | Format Name | `Commander` |
   | Format Code | `EDH` |
   | Scryfall Format Code | `commander` |
   | Default Layout | The one you just made |
   | Starting Life | `40` |
   | Commander Damage | Yes, with a maximum of `21` |
   | Poison Counters | Yes, with a maximum of `10` |

4. Press **Save Format**. Add others the same way.

## 7. Open it from phones and tablets

**Find the computer's address on your network.** It looks like `192.168.1.50`.

- **Windows:** run `ipconfig` and find **IPv4 Address** under your Wi-Fi or Ethernet adapter. Skip any
  adapter with "WSL" or "vEthernet" in its name.
- **Mac:** hold Option and click the Wi-Fi icon in the menu bar, or look in **System Settings →
  Network**.
- **Linux:** run `hostname -I` and use the first address.

**Open it on a phone** that's on the same Wi-Fi. Type the whole address, with `http://` and `:8080`:

```
http://192.168.1.50:8080
```

The browser may say "Not secure". That's expected: see
[Keeping it safe](#keeping-it-safe).

**Keep the address from changing.** Routers sometimes give a computer a new one. In your router's
settings, look for "DHCP reservation" or "static IP", and reserve this address for this computer.

**Tell the site its address.** In **Admin → Server Settings**, enter it as the **Site Address**, enter
your **Store Wi-Fi Name**, and press **Save QR Code Settings**. Printed event QR codes then open the
right page and tell players which Wi-Fi to join.

**In the Upkeep app**, sign in with the same address as the **Store or pod address**.

### If a phone can't open it

Check that `http://localhost:8080` works on the computer itself. If it doesn't, go to
[If something goes wrong](#if-something-goes-wrong). If it does:

- **The phone is on another network.** Turn off its mobile data and check the Wi-Fi name.
- **You're using guest Wi-Fi.** Most routers stop guests from reaching other devices. Look for a
  setting called "client isolation", "AP isolation" or "allow guests to access the local network".
  Changing it may also let guests reach your other devices, such as a cash register. It's safer to put
  the site's computer on the guest network too, if nothing else needs it.
- **Windows is blocking it.** In **Settings → Network & internet**, open your connection and set it to
  **Private network**. Then open PowerShell with **Run as administrator** and run:

  ```powershell
  New-NetFirewallRule -DisplayName "UntappedMTG LGS" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow -Profile Private
  ```

  If it still doesn't work, open **Windows Defender Firewall → Allow an app**, and tick **Private**
  beside Docker Desktop.
- **The Mac is blocking it.** In **System Settings → Network → Firewall → Options**, allow incoming
  connections for Docker.

## 8. Make it start by itself

The site starts whenever Docker does.

- **Windows and Mac:** in Docker Desktop, open **Settings → General** and turn on **Start Docker
  Desktop when you sign in to your computer**. It starts when someone **signs in**, not when the
  computer turns on. After a power cut or an overnight update, sign in to bring the site back.
- **Linux:** Docker starts with the computer, and nobody has to sign in.

Stop the computer from going to sleep:

- **Windows:** **Settings → System → Power**. Set sleep to **Never** when plugged in.
- **Mac:** **System Settings → Energy** (or **Battery → Options** on a laptop). Turn on **Prevent
  automatic sleeping when the display is off**.

Restart the computer once, sign in, and check that the site comes back.

## Adding players

Players open the site, press **Register** and fill in the form. They then wait until you press
**Approve** in **Admin → Users**. Approve the people you know, and tell them they can sign in.

**Email is optional.** With it, players type in a code sent to their address and don't need your
approval. It works from a computer at home or in a store. A Gmail account is the simplest way:
[Email Setup](email_setup.md).

## Backups

The site saves a copy of its database every night at 3:30 in the `backups` folder, and keeps 14 days.
The computer has to be on at that time. To pick another time, open `.env` in a text editor, change
`# BACKUP_TIME=03:30` to something like `BACKUP_TIME=20:00`, and run `docker compose up -d`.

**These copies are on the same computer, so they don't help if it breaks or is stolen.** Keep another
copy on a USB drive, another computer or cloud storage. Once a week is a good habit:

1. Sign in as an Admin and open **Admin → Backups**.
2. Press **Back Up Now**, and wait for the new backup to show up in the list.
3. Press **Download** beside it, and type your password.

The download is one `.zip` file with the database and the site's settings, including your email setup
and your store's link to UntappedMTG Central. Keep it private. It holds players' email addresses,
scrambled passwords and the site's own passwords.

It doesn't have the `.env` file. A new one works just as well, but if you changed yours by hand, keep
a note of what you changed.

### Restoring a backup

This **replaces everything on the site** with what's in the backup. To move to another computer, or
start again on this one, do steps 1 to 4 at the top of this page first, and skip step 5: the accounts
come back with the backup.

1. Unzip the download. Copy everything in it into the `backups` folder, inside `untappedmtg-lgs`. On
   Linux, copying into `backups` needs `sudo`.
2. Put the database back. Use the name of the `.dump` file you just copied:

   ```
   docker compose stop app
   docker compose exec db-backup pg_restore --clean --if-exists --no-owner --role=lgs_migrator --single-transaction --exit-on-error -d mtgapi /backups/mtgapi_2027-01-31_033000.dump
   docker compose up -d
   ```

   If the restore stops with an error, the site keeps the data it had.

3. Put the settings back. Skip this if you're only undoing a mistake in the database. Leave out any
   folder the download doesn't have:

   ```
   docker compose cp backups/Config app:/app/App_Files/
   docker compose cp backups/CentralSync app:/app/App_Files/
   docker compose cp backups/Images app:/app/App_Files/
   docker compose restart app
   ```

4. Delete `Config`, `CentralSync` and `Images` from the `backups` folder.
5. On another computer, do steps 7 and 8 at the top of this page again. It has a new address, unless
   you move the reservation to it.

Turn the old site off for good before you use the new one. If both run, they both send their games to
UntappedMTG Central as the same store.

The backups the site makes by itself in the `backups` folder work too, from step 2. They hold only the
database.

## Updating

The site doesn't update itself. Every month or so, when nobody is playing:

```
docker compose exec db-backup ./backup.sh --now
git pull
docker compose pull app
docker compose up -d --build
```

Run all four, in order. They make a backup, then update the app and its database together. The app may
not work if you update only one of them.

## Keeping it safe

- **Don't open a port for this site on your router** ("port forwarding"). It has no HTTPS, so
  passwords could be read on the way.
- On your own network, sign-ins aren't encrypted either. Use a Wi-Fi password, and ask players not to
  reuse a password from somewhere important.
- **Don't run `docker compose down -v`**, and don't use **Clean / Purge data** or **Reset to factory
  defaults** in Docker Desktop. Each one deletes the site's database. Uninstalling Docker Desktop can
  too.

## Using it away from the store

With this setup, the site only opens on your network.

| | Away from the store |
|---|---|
| Opening the site, signing in, RSVPs and event QR codes | Don't work |
| Upkeep | Keeps score anywhere, and sends its games the next time it can reach the site |
| Emails from the site, card data and pictures | Work. They only need the computer to have internet |
| [UntappedMTG Central](https://untappedmtg.app) | Works, if you turn it on |

**UntappedMTG Central** is the easiest way to let players see their stats from anywhere. Your site
sends it players, decks, games and events, and nothing has to reach your computer from outside. Turn it
on in **Admin → Server Settings → Connections**. Central also stores players' real names, but
never shows them publicly.

If you want the site itself open to everyone, run it on a rented server with a domain name and HTTPS:
[VPS Deployment Guide](vps_deployment.md). You can start here and restore your backup there later.

For a small pod, a private network app such as [Tailscale](https://tailscale.com) on the computer and
on each player's phone can also work. We haven't tested it.

Two smaller things need HTTPS, so they don't work here: installing the site as an app from Chrome on
Android (a home screen shortcut still works), and pages loading faster from a saved copy.

## If something goes wrong

Start with `docker compose ps`, then `docker compose logs app` or `docker compose logs db-init`.

| What you see | Try this |
|---|---|
| `cannot connect to the Docker daemon`, or a message about a missing pipe | Open Docker Desktop and wait until it says it's running |
| `docker` or `git` isn't recognized | Close the window and open a new one. If that doesn't help, install it again |
| Docker Desktop says virtualization is off | Turn it on in the computer's BIOS or UEFI settings. Search the web for your computer's model and "enable virtualization" |
| `no configuration file provided` | You're in another folder. Run `cd ~/untappedmtg-lgs` |
| A message about `.env`, `POSTGRES_PASSWORD` or `CHANGE_ME` | Do step 3 |
| `port is already allocated`, or the address is already in use | Something else uses 8080. Change `SITE_PORT=8080` in `.env` to another number, such as `8090`, run `docker compose up -d`, and use that number in the address |
| "Rate limit exceeded" when many people sign in or register at once | Wait a minute. With Docker Desktop, the site can't tell phones apart, so everyone shares a limit of 10 a minute |
| You lost the only Admin password | [Make another account an Admin](#make-another-account-an-admin) |

Still stuck? [Open an issue on GitHub](https://github.com/superdupa11/untappedmtg-lgs/issues) with the
message you see. Leave out passwords, and don't attach your `.env` file.

### Make another account an Admin

Register a new account first. If the site has no email, nobody can approve it, so use one that can
already sign in. Put its username in this command:

```
docker compose exec db psql -U postgres -d mtgapi -c "UPDATE APIUsers SET RoleID = 1 WHERE Username = 'their-username';"
```

It should print `UPDATE 1`.
