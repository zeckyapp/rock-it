# Use Rock it with your phone wallet

Rock it runs your own Zcash node on your Umbrel. Point your wallet at it, and
your wallet asks your own node about the chain instead of someone else's
server. Rock it holds no keys and no Zcash: your funds stay in your wallet.

This is the first version of this guide. The wallet steps come from our own
tests; a version with screenshots follows.

## What you need

- An Umbrel with Zecky Rock it installed and **In sync** (the first sync takes
  several days on a Raspberry Pi).
- For use away from home, and for Zodl, Vizor and Cake: a free Tailscale
  account, and the Tailscale app on your phone.

## Two addresses

| | Private address | Home address |
|---|---|---|
| Looks like | `https://rockit.<your-tailnet>.ts.net:9067` | `<umbrel-ip>:8137` |
| Encrypted | yes | no |
| Works | at home and away | only on your own Wi-Fi |
| Wallets | Lock it, Flip it, Zodl, Vizor, Cake | Lock it and Flip it |
| Needs | Tailscale on your phone | nothing |

Use the private address whenever you can.

## Find your address in Rock it

1. Open Zecky Rock it on your Umbrel.
2. Tap **Settings**.
3. Under **Connect a wallet**, tap **Turn on** next to the private address
   (once).
4. Follow the steps on the page: log in to Tailscale with the account your
   phone uses, and switch on **HTTPS Certificates** in the Tailscale admin
   console (DNS page) when the page asks.
5. When it shows your private address, tap **Copy**.

Turning it on puts the name `rockit.<your-tailnet>.ts.net` in public
certificate logs. Your home address and IP are not in them.

The home address is under **At home without Tailscale**.

## Zecky Lock it and Flip it

1. Open **Settings**, then **Network**.
2. Tap **Add a server**.
3. Paste your private address (or, at home only, your home address).
4. Tap **Check, save and use**.

## Vizor

1. Open the server setting and add a custom server (custom endpoint).
2. Paste your private address, with `https://` and `:9067`.

## Zodl

1. Tap **More**, then **Advanced Settings**.
2. Tap **Choose a server**, then **Custom**.
3. Enter `rockit.<your-tailnet>.ts.net:9067` (without `https://`).

## Cake Wallet

1. Open **Manage nodes** and tap **+**.
2. Address: `rockit.<your-tailnet>.ts.net` (without `https://`).
3. Port: `9067`.
4. Switch on **Use SSL**.
5. Save, and select the node.

Cake's signal bars stay low with this node; go by **Synced**.

## Zingo

Not yet. Zingo on iPhone could not find the `rockit.<your-tailnet>.ts.net`
name in our tests. We will update this guide when that changes.

## Check that it works

- The wallet shows **Synced** (or its own word for up to date), at the same
  block as the Rock it page.
- On the Rock it page, **Wallets** says **Ready**.

## Common problems

- **The wallet won't connect.** Is Tailscale on, on your phone (also at
  home)? Is the private address copied in full? In Cake, is **Use SSL** on?
- **A 100.x address doesn't work.** That's Umbrel's own Tailscale app, a
  different device. Use the private address from the Rock it page.
- **The home address doesn't work.** Only on your own Wi-Fi, never a guest
  network, and use the number (`192.168.x.x`), not `umbrel.local`.
- **The sync is stuck.** Look at the Rock it page: if it says **Wallets
  paused** or **Syncing**, the wallet waits for your node. When it says
  **In sync** and **Ready**, close and reopen the wallet.
- **Restoring a wallet with an old birthday takes long.** Your node has the
  whole chain, but a Raspberry Pi needs time to send years of blocks. Let it
  run; it only happens once.

Your phone talks to your own node; Rock it holds no Zcash.

Zecky Rock it is free and open source.
