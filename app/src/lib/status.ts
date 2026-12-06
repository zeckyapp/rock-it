import { Address, addressLabel } from './address';
import { rockRequest } from './https';

/** What the Rock it status page reports (status/server.py, /api/status). */
/** The phases this app knows. Newer Rocks may send others. */
export type KnownPhase =
  | 'starting'
  | 'syncing'
  | 'opening'
  | 'ready'
  | 'update'
  | 'paused';

/**
 * When the node stops for its next update (Rock it 0.3.21 and newer).
 * Times are unix seconds; `around` is when the stop block is expected.
 */
export interface NodeUpdate {
  stopHeight: number;
  blocksLeft: number;
  by?: number;
  around?: number;
  /** Within 14 days. */
  warn: boolean;
  /** Within 48 hours. */
  soon: boolean;
}

export interface RockStatus {
  /** A KnownPhase, or a phase from a newer Rock it. */
  phase: string;
  node: {
    reachable: boolean;
    chain?: string;
    height?: number;
    estimatedHeight?: number;
    progress?: number;
    peers?: number | null;
    /** Shielded and total ZEC in zatoshi (Rock it 0.3.6 and newer). */
    pools?: { shieldedZat: number; totalZat: number } | null;
  };
  walletServer: { open: boolean; port: number; height?: number };
  /** The next node stop, or null. */
  update: NodeUpdate | null;
  disk: { free: number; total: number } | null;
  /** Whether other Zcash nodes can connect in (null on older Rocks). */
  privacy: { inbound: boolean } | null;
  /**
   * The one encrypted address for every wallet, when Connect (Tailscale) is
   * on (Rock it 0.3.10 and newer). Null when it is off.
   */
  otherWallets: { name: string; address: string } | null;
  version: string;
}

/** rockit.tail1234.ts.net, nothing else. */
const TS_NAME =
  /^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*\.ts\.net$/;

/**
 * Accepts only https://<that same name>.ts.net:<port>, so an odd reply can
 * never put some other address on the screen for the owner to copy.
 */
export function parseOtherWallets(
  raw: unknown,
): { name: string; address: string } | null {
  if (raw == null || typeof raw !== 'object') return null;
  const o = raw as Record<string, unknown>;
  const name = typeof o.name === 'string' ? o.name.toLowerCase() : '';
  const address = typeof o.address === 'string' ? o.address.toLowerCase() : '';
  if (!TS_NAME.test(name) || name.length > 253) return null;
  const m = /^https:\/\/([^/:]+):(\d{1,5})$/.exec(address);
  if (m == null || m[1] !== name) return null;
  const port = Number(m[2]);
  if (port < 1 || port > 65535) return null;
  return { name, address };
}

const PHASES: readonly string[] = [
  'starting',
  'syncing',
  'opening',
  'ready',
  'update',
  'paused',
];

/** Whether this app knows the phase (others get a calm "update the app"). */
export function knownPhase(phase: string): phase is KnownPhase {
  return PHASES.includes(phase);
}

const num = (v: unknown): number | undefined =>
  typeof v === 'number' && Number.isFinite(v) ? v : undefined;

/** Checks the `update` part of a status reply. */
export function parseUpdate(raw: unknown): NodeUpdate | null {
  if (raw == null || typeof raw !== 'object') return null;
  const u = raw as Record<string, unknown>;
  const stopHeight = num(u.stopHeight);
  const blocksLeft = num(u.blocksLeft);
  if (stopHeight == null || blocksLeft == null) return null;
  const by = num(u.by);
  return {
    stopHeight,
    blocksLeft,
    by,
    around: num(u.around) ?? by,
    warn: u.warn === true,
    soon: u.soon === true,
  };
}

const MONTHS = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
];

/** "10 Dec", in the phone's own time zone. `seconds` is unix time. */
export function shortDate(seconds: number): string {
  const d = new Date(seconds * 1000);
  return `${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

/** Checks the shape of a status reply. Returns null if it is not one. */
export function parseStatus(raw: unknown): RockStatus | null {
  if (raw == null || typeof raw !== 'object') return null;
  const r = raw as Record<string, unknown>;
  const phase = typeof r.phase === 'string' ? r.phase : '';
  if (!/^[a-z][a-z0-9_-]{0,31}$/.test(phase)) return null;
  const node = (r.node ?? {}) as Record<string, unknown>;
  const ws = (r.walletServer ?? {}) as Record<string, unknown>;
  const disk = r.disk as Record<string, unknown> | null | undefined;
  const pv = r.privacy as Record<string, unknown> | null | undefined;
  const pl = node.pools as Record<string, unknown> | null | undefined;
  const shieldedZat = num(pl?.shieldedZat);
  const totalZat = num(pl?.totalZat);
  const free = num(disk?.free);
  const total = num(disk?.total);
  return {
    phase,
    node: {
      reachable: node.reachable === true,
      chain: typeof node.chain === 'string' ? node.chain : undefined,
      height: num(node.height),
      estimatedHeight: num(node.estimatedHeight),
      progress: num(node.progress),
      peers: num(node.peers) ?? null,
      pools:
        shieldedZat != null && totalZat != null && totalZat > 0
          ? { shieldedZat, totalZat }
          : null,
    },
    walletServer: {
      open: ws.open === true,
      port: num(ws.port) ?? 8137,
      height: num(ws.height),
    },
    update: parseUpdate(r.update),
    disk: free != null && total != null ? { free, total } : null,
    privacy:
      pv != null && typeof pv.inbound === 'boolean'
        ? { inbound: pv.inbound }
        : null,
    otherWallets: parseOtherWallets(r.otherWallets),
    version: typeof r.version === 'string' ? r.version : '',
  };
}

/** Why a check failed, in words the owner can act on. */
export class RockError extends Error {
  constructor(
    message: string,
    readonly kind:
      | 'unreachable'
      | 'login'
      | 'notRockIt'
      | 'unpaired'
      | 'code'
      | 'pin',
  ) {
    super(message);
  }
}

/**
 * Asks one address for the status over HTTPS, with this phone's key from
 * pairing and the Rock's certificate fingerprint. Throws a RockError.
 */
export async function fetchStatus(
  address: Address,
  key: string,
  pin: string,
  timeoutMs = 6000,
): Promise<RockStatus> {
  if (!pin) {
    throw new RockError(
      'Pair this iPhone again to switch to the encrypted connection.',
      'unpaired',
    );
  }
  const reply = await rockRequest(address, '/phone/status', {
    pin,
    headers: { Authorization: `Bearer ${key}` },
    timeoutMs,
  });
  const status = reply.status === 200 ? parseStatus(reply.json) : null;
  if (status != null) return status;
  if (reply.status === 401 && reply.json?.error === 'unpaired') {
    throw new RockError(
      'This iPhone is no longer paired with your Rock. Pair it again with the code on your Umbrel.',
      'unpaired',
    );
  }
  throw new RockError(
    `${addressLabel(address)} answered, but it is not Rock it 0.3.0 or newer.`,
    'notRockIt',
  );
}

const fmt = (n: number) => Math.round(n).toLocaleString('en-US');

export function formatGB(bytes: number): string {
  return `${fmt(bytes / 1e9)} GB`;
}

/** Same words as the Rock it page on the Umbrel. */
export function updateText(s: RockStatus): string {
  const at = s.update ? ` at block ${fmt(s.update.stopHeight)}` : '';
  return `Waiting for the Zakura update. Your node takes a short break${at} until its update arrives; when Zecky Rock it shows an update in the Umbrel App Store, install it. Wallets can use a public server through Tor in the meantime. Your funds are safe.`;
}

export function pausedText(s: RockStatus): string {
  const h = s.node.height;
  const w = s.walletServer.height;
  const node = h != null ? ` is at block ${fmt(h)}` : ' is running';
  const wallet = w != null ? ` at ${fmt(w)}` : '';
  return `Your node${node}, but the wallet server stopped${wallet}. Wallets that use your Rock see old data. Restart Zecky Rock it; if it stays, look for a Rock it update.`;
}

const when = (u: NodeUpdate) =>
  u.around != null ? shortDate(u.around) : 'soon';

export function soonText(u: NodeUpdate): string {
  return `Your node takes a short break around ${when(
    u,
  )} until its update arrives. Wallets that use this node can use a public server through Tor in the meantime.`;
}

export function warnText(u: NodeUpdate): string {
  const before = u.around != null ? ` before ${shortDate(u.around)}` : ' soon';
  return `Node update follows. Zakura's next version is expected${before}; Rock it will update when it's out.`;
}

export const UNKNOWN_TEXT =
  "Rock it reports a state this app doesn't know yet; update the app";

export interface Summary {
  /** Big word on the screen. */
  headline: string;
  /** One line under it. */
  detail: string;
  /** 0 to 1 for the ring. */
  progress: number;
  tone: 'ok' | 'busy';
}

/** Turns a status into what the main screen says. */
export function summarize(s: RockStatus): Summary {
  const height = s.node.height ?? 0;
  const estimated = Math.max(s.node.estimatedHeight ?? 0, height);
  switch (s.phase) {
    case 'starting':
      return {
        headline: 'Starting',
        detail: 'The node is starting',
        progress: 0,
        tone: 'busy',
      };
    case 'syncing': {
      const p = Math.min(Math.max(s.node.progress ?? 0, 0), 1);
      return {
        headline: `${(Math.floor(p * 1000) / 10).toFixed(1)}%`,
        detail: `Syncing · block ${fmt(height)} of ${fmt(estimated)}`,
        progress: p,
        tone: 'busy',
      };
    }
    case 'opening':
      return {
        headline: 'Almost ready',
        detail: 'Opening the wallet port',
        progress: 1,
        tone: 'busy',
      };
    case 'ready':
      if (s.update?.soon) {
        return {
          headline: 'Short break ahead',
          detail: soonText(s.update),
          progress: 1,
          tone: 'ok',
        };
      }
      return {
        headline: 'Synced',
        detail: `Block ${fmt(height)} · checked by you`,
        progress: 1,
        tone: 'ok',
      };
    case 'update':
      return {
        headline: 'Paused',
        detail: updateText(s),
        progress: 1,
        tone: 'busy',
      };
    case 'paused':
      return {
        headline: 'Wallets paused',
        detail: pausedText(s),
        progress: 1,
        tone: 'busy',
      };
    default:
      return {
        headline: 'Update the app',
        detail: UNKNOWN_TEXT,
        progress: 0,
        tone: 'busy',
      };
  }
}

export interface Tile {
  title: string;
  text: string;
  subtext: string;
}

/** The four tiles, with the same words as the Umbrel's Zcash node widget. */
export function tiles(s: RockStatus): Tile[] {
  const n = s.node;
  const p = n.reachable ? n.pools : null;
  const peers = n.reachable ? n.peers : null;
  return [
    {
      title: 'Shielded',
      text: p ? `${((p.shieldedZat * 100) / p.totalZat).toFixed(0)}%` : '–',
      subtext: 'of ZEC',
    },
    {
      title: 'Network',
      text: peers == null ? '–' : fmt(peers),
      subtext: 'peers',
    },
    {
      title: 'Wallets',
      text:
        s.phase === 'paused'
          ? 'Paused'
          : s.walletServer.open
          ? 'Ready'
          : 'Not ready',
      subtext: '',
    },
    // Rock it is Private only: it never announces the home IP as a node.
    { title: 'Mode', text: 'Private', subtext: 'node' },
  ];
}

export interface Hero {
  /** The word on the coin's plate. */
  plate: string;
  /** The big number, and the small word after it. */
  value: string;
  unit: string;
  /** The line under the number. */
  line: string;
  /** A second, quieter line; `accent` is the gold part at its start. */
  accent: string;
  rest: string;
  /** 0 to 1 for the ring around the coin. */
  progress: number;
  /** The status in the bottom bar. */
  status: string;
  tone: 'ok' | 'busy' | 'off';
  /** A calm paragraph under it, with an optional gold title. */
  notice: { title: string; text: string } | null;
}

/**
 * What the main screen says, in the Lock it layout: a plate on the coin,
 * one big number and two lines. `s` is null while looking, or when the
 * Rock can't be reached (`out` true).
 */
export function hero(s: RockStatus | null, out = false): Hero {
  if (s == null) {
    return out
      ? {
          plate: 'OFFLINE',
          value: '–',
          unit: '',
          line: 'Your Rock is out of reach',
          accent: '',
          rest: '',
          progress: 0,
          status: 'Out of reach',
          tone: 'off',
          notice: null,
        }
      : {
          plate: 'LOOKING',
          value: '–',
          unit: '',
          line: 'Knocking on your Rock',
          accent: '',
          rest: '',
          progress: 0,
          status: 'Looking…',
          tone: 'busy',
          notice: null,
        };
  }
  const height = s.node.height ?? 0;
  const estimated = Math.max(s.node.estimatedHeight ?? 0, height);
  const t = tiles(s);
  const shielded = t[0].text === '–' ? '' : `${t[0].text} shielded`;
  const peers = s.node.peers;
  const peerText = peers == null ? '' : ` · ${fmt(peers)} peers`;
  switch (s.phase) {
    case 'starting':
      return {
        plate: 'STARTING',
        value: '–',
        unit: '',
        line: 'The node is starting',
        accent: '',
        rest: '',
        progress: 0,
        status: 'Starting',
        tone: 'busy',
        notice: null,
      };
    case 'syncing': {
      const p = Math.min(Math.max(s.node.progress ?? 0, 0), 1);
      return {
        plate: 'SYNCING',
        value: `${(Math.floor(p * 1000) / 10).toFixed(1)}%`,
        unit: 'synced',
        line: `Block ${fmt(height)} of ${fmt(estimated)}`,
        accent: '',
        rest: 'Your Rock keeps going when the app is closed',
        progress: p,
        status: 'Syncing',
        tone: 'busy',
        notice: null,
      };
    }
    case 'opening':
      return {
        plate: 'ALMOST',
        value: fmt(height),
        unit: 'block',
        line: 'Opening the wallet port',
        accent: '',
        rest: '',
        progress: 1,
        status: 'Almost ready',
        tone: 'busy',
        notice: null,
      };
    case 'ready':
      return {
        plate: 'SYNCED',
        value: fmt(height),
        unit: 'block',
        line: `Checked by you${peerText}`,
        accent: shielded,
        rest: `${shielded ? ' · ' : ''}Private node`,
        progress: 1,
        status: 'Synced',
        tone: 'ok',
        notice: s.update?.soon
          ? { title: 'Short break ahead', text: soonText(s.update) }
          : s.update?.warn
          ? { title: '', text: warnText(s.update) }
          : null,
      };
    case 'update':
      return {
        plate: 'PAUSED',
        value: 'Paused',
        unit: '',
        line: '',
        accent: '',
        rest: '',
        progress: 1,
        status: 'Paused',
        tone: 'busy',
        notice: { title: '', text: updateText(s) },
      };
    case 'paused':
      return {
        plate: 'PAUSED',
        value: 'Wallets paused',
        unit: '',
        line: '',
        accent: '',
        rest: '',
        progress: 1,
        status: 'Wallets paused',
        tone: 'busy',
        notice: { title: '', text: pausedText(s) },
      };
    default:
      return {
        plate: 'NEW',
        value: '–',
        unit: '',
        line: UNKNOWN_TEXT,
        accent: '',
        rest: '',
        progress: 0,
        status: 'Update the app',
        tone: 'busy',
        notice: null,
      };
  }
}
