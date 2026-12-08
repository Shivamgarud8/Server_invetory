# TagID SSH helper (one-click Connect)

The **Connect** button on an SSH credential opens a new terminal on your Ubuntu desktop and logs in
automatically. A small helper on your own PC does this; the portal never runs commands on your PC by itself.

## Install (once per PC, no sudo needed for the helper)

```bash
sudo apt install sshpass                         # for password logins
cd Server_invetory/scripts/tagid-ssh             # this folder, from your copy of the repository
./install.sh https://your-portal-address         # the address you open the portal with
```

Run `./install.sh` again with another address to allow a second portal. The first time you click
**Connect**, the browser asks whether it may open "TagID SSH helper": allow it.

Remove it with `./uninstall.sh`.

## How it works and why it is safe

1. **Connect** asks the portal for a one-time token. You need the *view password* permission. It is
   written to the audit log as `SSH_CONNECT_STARTED`.
2. The browser opens `tagid-ssh://connect?api=<portal>&t=<token>`. The link holds the token, never the
   password. The token works **once**, for **60 seconds**, and is stored only as a hash.
3. The helper accepts only portals listed in `~/.config/tagid-ssh/config` (written by `install.sh`). A
   link on any other website is refused.
4. The helper opens gnome-terminal and exchanges the token for host, port, user and password or key
   (`SSH_CONNECTED` in the audit log).
5. It runs `sshpass -e ssh -o StrictHostKeyChecking=accept-new -p <port> -- user@host`. The password goes
   through the `SSHPASS` environment variable, never the command line. A private key goes into a temporary
   0600 file, which is deleted when ssh ends.

The first connection to a new server adds its host key to `~/.ssh/known_hosts`. If a server's key later
changes, ssh stops and warns you.

## HTTPS with your own certificate authority

If the portal uses an internal CA, add its certificate file to the config:

```
echo "ca_file=/path/to/internal-ca.pem" >> ~/.config/tagid-ssh/config
```

## If Connect does nothing

- The helper is not installed, or the browser blocked the link: run `./install.sh` and allow the prompt.
- `xdg-mime query default x-scheme-handler/tagid-ssh` should print `tagid-ssh.desktop`.
- Use **Copy ssh command** in the portal instead. It copies the command without the password.
