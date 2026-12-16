# Other wallets (Zodl, Vizor, Cake, …)

The option on the Rock it page (Settings, Private address) that lets any
Zcash wallet with a custom-server setting use the Rock, at home and away.
Status: the private address is built (Settings, Private address) and in use
since Rock it 0.3.11; Zodl, Vizor and Cake Wallet sync through it. This page
keeps the design notes and what was found on the way.

**One limit for other wallets:** Rock it's Zaino leaves the completing block
hash of subtree roots empty (see the patches in the README). Wallets on the
ECC SDK (Zecky, Zodl) do not use it. A wallet that does will not work with
Rock it.

## Why

Zecky Lock it and Flip it reach Zaino on the home address without TLS (they
are patched to allow that on private addresses). Stock wallets such as Zodl
and Vizor only connect over HTTPS with a certificate they trust, so they
cannot use the Rock today. The plain wallet port also lets anyone on the home
network see that a Zcash wallet is in use and when it sends.

## Proven by hand

On a Raspberry Pi 5 with umbrelOS and its Tailscale app (October 2026):

    tailscale serve --bg --https=9067 http://127.0.0.1:8137

- Zodl: custom server `<name>.<tailnet>.ts.net:9067`, syncs and shows the
  balance.
- Vizor: custom endpoint `https://<name>.<tailnet>.ts.net:9067`, syncs and
  sends.

Tailscale ends TLS with a publicly trusted certificate and passes gRPC on to
Zaino unchanged.

Cake Wallet, tested 9 December 2026 on Rock it 0.3.24: Manage nodes, +,
address `rockit.<tailnet>.ts.net`, port 9067, **Use SSL on**. It syncs. Its
signal bars stay low with this node; go by "Synced". Two traps, seen with a
tester on 10 December 2026: Cake refuses an address with `https://` in front
("Please enter a IPv4 address"), so type the name alone; and with Use SSL off
it saves the node but cannot connect (`AnyhowException(code: 'Unknown e…`),
because port 9067 only speaks HTTPS.

Umbrel's own Tailscale app does not work for this: its 100.x address is a
different Tailscale device from the Rock's own, the Rock's wallet port is not
served there, and a bare IP address cannot carry a certificate the wallets
trust. A tester entered `100.x:9067` in Cake and it did not sync; with
`rockit.<tailnet>.ts.net:9067` it did (9 December 2026). The page now says
so next to the address.

Alternative for owners who already run a Tailscale subnet router at home: a
tester (10 December 2026) connected Cake away from home to the Umbrel's home
address (`192.168.1.x` and the wallet port) through Tailscale subnet routing,
and it syncs. Tailscale encrypts the way there; only the last step on the home
network is the plain wallet port. A network elsewhere that uses the same
address range (for example a hotel or office on 192.168.1.x) can conflict with
the route. The private address has no such clash, so it stays the advice. The
page mentions this under Home Wi-Fi only.

## What the owner sees

On the Rock it page, under the addresses:

- **Other wallets (Zodl, Vizor, …): Off** · *Turn on*
- Turn on → explains what becomes public (below) → shows a Tailscale login
  link → after login: the address with a copy button and how to enter it
  in Zodl and Vizor.
- If HTTPS certificates are off in the owner's Tailscale account, the page
  says so and where to switch them on (one switch in the admin console).
- Turn off → Rock it logs out of Tailscale; the address stops working.

The owner needs a Tailscale account and the Tailscale app on the phone. No
Terminal or SSH. Owners who only use Zecky never see any of this.

## Privacy: what becomes public

A trusted HTTPS certificate is logged in public certificate-transparency
logs. Once the option is on, the name `rockit.<tailnet>.ts.net` is public.
It does not reveal the home address or IP. There is no way around this with
a certificate that Zodl and Vizor trust, so the option is off by default and
the page says this before turning it on.

The address only answers inside the owner's own Tailscale network, not on
the internet.

## How it works

- A `tailscale` container in Rock it (official image, pinned by digest),
  hostname `rockit`, userspace networking, state in `data/tailscale`.
- It runs `tailscaled` directly as user 1000 (not root, no start script).
- Its Serve config: HTTPS on 9067 → Zaino on Rock it's own network, and
  port 8139 passed on to the status server's own HTTPS port, for the Rock it
  iPhone app. Nothing else is served; no subnet routes, no exit node, no
  Tailscale SSH, and Funnel (the public internet) is switched off.
- Until the owner logs in, it is not on any tailnet and serves nothing.
- The status server drives it through Tailscale's local API (a socket shared
  between the two containers): read the state and login link, start a login,
  log out. Since Rock it 0.3.21 the status server gets only that socket, not
  the folder with Tailscale's state (the Rock's identity in the tailnet).

## Prototype results (October 2026)

Tried by hand on the home Umbrel, next to Rock it 0.3.8:

- Tailscale's start script (`containerboot`) waits 60 seconds for a login,
  then stops; Docker restarts it in a loop. Rock it runs `tailscaled`
  directly instead (`--tun=userspace-networking`), which waits quietly,
  logged out, until the page starts a login.
- The local API lets only tailscaled's own user make changes. Run as root,
  the status server (user 1000) got 403 on `login-interactive`. Run as user
  1000, the same as the status server, it got 204. Tailscale then also runs
  without root.
- Through the local API the status server can do everything the page
  needs: `PATCH /localapi/v0/prefs` (hostname `rockit`), `POST
  /localapi/v0/login-interactive`, `GET /localapi/v0/status` (`AuthURL`,
  `BackendState`, `Self.DNSName`, `CertDomains`), `POST
  /localapi/v0/serve-config` and log out.
- Serve in userspace mode proxies to Zaino on Rock it's own network
  (`http://10.137.42.11:8137`). Vizor connected to
  `https://rockit.<tailnet>.ts.net:9067` within a second.

## Open questions left

1. The Tailscale container sits on Rock it's own network, so it could reach
   the node's RPC (no password). Accepted for now: Tailscale serves only the
   ports above, and the image is pinned. Cookie login on the RPC is planned
   for Rock it 0.3.22.
2. Whether Lock it and Flip it can move to the same HTTPS address for good,
   so the plain wallet port can close.

## Testers

Nothing changes for testers who only use Zecky. Testers who want Zodl or
Vizor: Tailscale account, HTTPS switch on, then Turn on on the page.
