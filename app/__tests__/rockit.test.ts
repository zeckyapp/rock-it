import {
  isPrivate,
  isTailscale,
  parseAddress,
  shortLabel,
} from '../src/lib/address';
import { checkRock } from '../src/lib/check';
import { noAnswer } from '../src/lib/https';
import { parseRock } from '../src/lib/rock';
import { cleanCode, pairFirst, pairWith, parsePairLink } from '../src/lib/pair';
import {
  fetchStatus,
  hero,
  parseOtherWallets,
  parseStatus,
  parseUpdate,
  RockError,
  shortDate,
  summarize,
  tiles,
} from '../src/lib/status';

jest.mock('react-native', () => ({
  Platform: { OS: 'ios' },
  Settings: { get: () => undefined, set: () => {} },
}));
jest.mock('react-native-keychain', () => ({}));
const PIN = 'We6e8QC7FrbhTr9vp9oaP9bpNU9LNu9Erqxzb3NSxa8';
const mockCalls: { url: string; options: Record<string, unknown> }[] = [];
let mockAnswer: (
  url: string,
  options: Record<string, unknown>,
) => Promise<{ status: number; body: string; pin: string }>;
jest.mock('rockit-tls', () => ({
  pinnedRequest: (url: string, options: Record<string, unknown>) => {
    mockCalls.push({ url, options });
    return mockAnswer(url, options);
  },
}));
function reply(status: number, body: unknown, pin = PIN) {
  return Promise.resolve({ status, body: JSON.stringify(body), pin });
}
beforeEach(() => {
  mockCalls.length = 0;
});

const ready = {
  phase: 'ready',
  node: {
    reachable: true,
    chain: 'main',
    height: 3520104,
    estimatedHeight: 3520104,
    progress: 1,
    peers: 8,
    pools: { shieldedZat: 496315466000000, totalZat: 1500000000000000 },
  },
  walletServer: { open: true, port: 8137 },
  disk: { free: 1.62e12, total: 2e12 },
  privacy: { inbound: false },
  version: '0.1.1',
};

describe('addresses', () => {
  it('reads what people type', () => {
    expect(parseAddress('192.168.1.20')).toEqual({
      host: '192.168.1.20',
      port: 8139,
    });
    expect(parseAddress(' http://Umbrel.local:8138/ ')).toEqual({
      host: 'umbrel.local',
      port: 8139,
    });
    expect(parseAddress('192.168.1.8:8137')).toEqual({
      host: '192.168.1.8',
      port: 8139,
    });
    expect(parseAddress('192.168.1.20:99999')).toBeNull();
    expect(parseAddress('not an address')).toBeNull();
  });

  it('shows the address without the usual port', () => {
    expect(shortLabel({ host: '192.168.1.8', port: 8139 })).toBe('192.168.1.8');
    expect(shortLabel({ host: '192.168.1.8', port: 9000 })).toBe(
      '192.168.1.8:9000',
    );
  });

  it('knows home and Tailscale ranges', () => {
    expect(isTailscale('100.101.102.103')).toBe(true);
    expect(isTailscale('100.20.1.1')).toBe(false);
    expect(isTailscale('umbrel.tail1234.ts.net')).toBe(true);
    expect(isPrivate('192.168.1.20')).toBe(true);
    expect(isPrivate('172.20.0.1')).toBe(true);
    expect(isPrivate('8.8.8.8')).toBe(false);
  });
});

describe('status', () => {
  it('accepts a real reply and rejects others', () => {
    expect(parseStatus(ready)?.node.height).toBe(3520104);
    expect(parseStatus({})).toBeNull();
    expect(parseStatus({ phase: 7 })).toBeNull();
    expect(parseStatus({ phase: '<b>x</b>' })).toBeNull();
    expect(parseStatus('<html>')).toBeNull();
  });

  it('says it plainly', () => {
    expect(summarize(parseStatus(ready)!)).toMatchObject({
      headline: 'Synced',
      detail: 'Block 3,520,104 · checked by you',
      tone: 'ok',
    });
    const syncing = parseStatus({
      ...ready,
      phase: 'syncing',
      node: { ...ready.node, height: 1480000, progress: 0.42099 },
    })!;
    expect(summarize(syncing)).toMatchObject({
      headline: '42.0%',
      detail: 'Syncing · block 1,480,000 of 3,520,104',
    });
  });
});

describe('no answer', () => {
  it('points at the local network setting at home, at Tailscale away', () => {
    expect(noAnswer({ host: '192.168.1.20', port: 8139 })).toContain(
      'Settings › Rock it › Local Network',
    );
    const away = noAnswer({ host: 'rockit.tail1234.ts.net', port: 8139 });
    expect(away).toContain('Tailscale is on');
    expect(away).not.toContain('Local Network');
  });
});

describe('the one address for every wallet', () => {
  const ts = {
    name: 'rockit.tail1234.ts.net',
    address: 'https://rockit.tail1234.ts.net:9067',
  };

  it('shows it only when Connect is on', () => {
    expect(parseStatus(ready)!.otherWallets).toBeNull();
    expect(parseStatus({ ...ready, otherWallets: ts })!.otherWallets).toEqual(
      ts,
    );
  });

  it('takes the wallet port from the Rock', () => {
    const s = parseStatus({
      ...ready,
      walletServer: { open: true, port: 18137 },
    })!;
    expect(s.walletServer.port).toBe(18137);
  });

  it('accepts nothing but https on the same ts.net name', () => {
    const bad = [
      { ...ts, address: 'http://rockit.tail1234.ts.net:9067' },
      { ...ts, address: 'https://evil.example.com:9067' },
      { ...ts, address: 'https://rockit.tail1234.ts.net.evil.com:9067' },
      { ...ts, address: 'https://other.tail1234.ts.net:9067' },
      { ...ts, address: 'https://rockit.tail1234.ts.net:9067/path' },
      { ...ts, address: 'https://rockit.tail1234.ts.net' },
      { ...ts, address: 'https://rockit.tail1234.ts.net:99999' },
      { name: 'example.com', address: 'https://example.com:9067' },
      { name: 42, address: ts.address },
      'https://rockit.tail1234.ts.net:9067',
      null,
    ];
    for (const b of bad) expect(parseOtherWallets(b)).toBeNull();
    expect(parseOtherWallets(ts)).toEqual(ts);
  });
});

describe('the main screen', () => {
  it('says synced with the block, peers and shielded share', () => {
    const h = hero(parseStatus(ready));
    expect(h).toMatchObject({
      plate: 'SYNCED',
      value: '3,520,104',
      unit: 'block',
      line: 'Checked by you · 8 peers',
      accent: '33% shielded',
      rest: ' · Private node',
      progress: 1,
      status: 'Synced',
      tone: 'ok',
    });
  });

  it('shows the sync as a percentage and the ring follows it', () => {
    const h = hero(
      parseStatus({
        ...ready,
        phase: 'syncing',
        node: { ...ready.node, height: 1480000, progress: 0.42099 },
      }),
    );
    expect(h).toMatchObject({
      plate: 'SYNCING',
      value: '42.0%',
      unit: 'synced',
      line: 'Block 1,480,000 of 3,520,104',
      status: 'Syncing',
      tone: 'busy',
    });
    expect(h.progress).toBeCloseTo(0.42099);
  });

  it('is calm while looking and dull when out of reach', () => {
    expect(hero(null)).toMatchObject({ plate: 'LOOKING', tone: 'busy' });
    expect(hero(null, true)).toMatchObject({
      plate: 'OFFLINE',
      status: 'Out of reach',
      tone: 'off',
      progress: 0,
    });
  });

  it('keeps every plate word short enough for the coin', () => {
    const words = [hero(null).plate, hero(null, true).plate];
    for (const phase of [
      'starting',
      'syncing',
      'opening',
      'ready',
      'update',
      'paused',
      'party',
    ]) {
      words.push(hero(parseStatus({ ...ready, phase })).plate);
    }
    for (const w of words) expect(w.length).toBeLessThanOrEqual(8);
  });
});

describe('tiles', () => {
  it('shows the four tiles with the Umbrel words', () => {
    expect(tiles(parseStatus(ready)!)).toEqual([
      { title: 'Shielded', text: '33%', subtext: 'of ZEC' },
      { title: 'Network', text: '8', subtext: 'peers' },
      { title: 'Wallets', text: 'Ready', subtext: '' },
      { title: 'Mode', text: 'Private', subtext: 'node' },
    ]);
  });

  it('shows a dash when the node is not there yet', () => {
    const t = tiles(
      parseStatus({
        phase: 'starting',
        node: { reachable: false },
        walletServer: { open: false, port: 8137 },
        disk: null,
        privacy: { inbound: true },
        version: '0.3.9',
      })!,
    );
    // Never 'Supporter', even if an older Rock reports inbound.
    expect(t.map(x => x.text)).toEqual(['–', '–', 'Not ready', 'Private']);
    expect(t[0].subtext).toBe('of ZEC');
  });
});

describe('a Rock', () => {
  it('needs at least one address', () => {
    expect(parseRock(JSON.stringify({ name: 'x' }))).toBeNull();
    expect(
      parseRock(JSON.stringify({ name: '', home: '192.168.1.20' })),
    ).toEqual({
      name: 'My Rock',
      home: { host: '192.168.1.20', port: 8139 },
      away: null,
      deviceId: null,
      pin: null,
    });
    expect(
      parseRock(JSON.stringify({ home: 'umbrel.local', deviceId: 'ab12' }))
        ?.deviceId,
    ).toBe('ab12');
  });

  it('tries home first, then Tailscale', async () => {
    const rock = parseRock(
      JSON.stringify({
        name: 'Rock',
        home: '192.168.1.20',
        away: '100.101.102.103',
      }),
    )!;
    const seen: string[] = [];
    const reached = await checkRock(rock, 'k', async a => {
      seen.push(a.host);
      if (a.host === '192.168.1.20') {
        throw new RockError('No mockAnswer', 'unreachable');
      }
      return parseStatus(ready)!;
    });
    expect(seen).toEqual(['192.168.1.20', '100.101.102.103']);
    expect(reached.via).toBe('away');
  });

  it('keeps the error that says the most', async () => {
    const rock = parseRock(
      JSON.stringify({ home: '192.168.1.20', away: '100.101.102.103' }),
    )!;
    await expect(
      checkRock(rock, 'k', async a => {
        throw a.host === '192.168.1.20'
          ? new RockError('Login', 'login')
          : new RockError('No mockAnswer', 'unreachable');
      }),
    ).rejects.toMatchObject({ kind: 'login' });
  });
});

describe('pairing', () => {
  it('reads codes the way people type them', () => {
    expect(cleanCode('k7qm-3xpa')).toBe('K7QM3XPA');
    expect(cleanCode(' K7QM 3XPA ')).toBe('K7QM3XPA');
    expect(cleanCode('K7QM3XP')).toBeNull();
    expect(cleanCode('K7QM3XP0')).toBeNull(); // no zero in codes
  });

  it('reads the home address next to a Tailscale name', () => {
    const ts = 'rockit.tail1234.ts.net';
    expect(
      parsePairLink(
        `rockit://pair?h=${ts}&l=192.168.1.20&c=K7QM3XPA&t=8139&k=${PIN}`,
      ),
    ).toEqual({
      address: { host: ts, port: 8139 },
      home: { host: '192.168.1.20', port: 8139 },
      code: 'K7QM3XPA',
      pin: PIN,
    });
    // Never a public or a second Tailscale address as "home".
    for (const l of ['8.8.8.8', 'evil.example.com', '100.101.102.103']) {
      expect(
        parsePairLink(`rockit://pair?h=${ts}&l=${l}&c=K7QM3XPA`),
      ).toBeNull();
    }
  });

  it('pairs at home first, then through Tailscale', async () => {
    const home = { host: '192.168.1.20', port: 8139 };
    const away = { host: 'rockit.tail1234.ts.net', port: 8139 };
    const ok = { deviceId: 'd1', key: 'k', pin: PIN };
    const tried: string[] = [];
    const homeOff = async (a: { host: string }) => {
      tried.push(a.host);
      if (a.host === home.host) {
        throw new RockError('No answer', 'unreachable');
      }
      return ok;
    };
    const r = await pairFirst([home, away], 'K7QM3XPA', 'x', PIN, homeOff);
    expect(r.via).toEqual(away);
    expect(tried).toEqual([home.host, away.host]);

    // A wrong code stops at once: no second try on the other address.
    tried.length = 0;
    const wrong = async (a: { host: string }) => {
      tried.push(a.host);
      throw new RockError('wrong', 'code');
    };
    await expect(
      pairFirst([home, away], 'K7QM3XPA', 'x', PIN, wrong),
    ).rejects.toMatchObject({ kind: 'code' });
    expect(tried).toEqual([home.host]);
  });

  it('reads the QR link, only for private addresses', () => {
    expect(
      parsePairLink(`rockit://pair?h=umbrel.local&c=K7QM3XPA&t=8139&k=${PIN}`),
    ).toEqual({
      address: { host: 'umbrel.local', port: 8139 },
      code: 'K7QM3XPA',
      pin: PIN,
    });
    expect(
      parsePairLink('rockit://pair?h=100.101.102.103&c=K7QM3XPA')?.address,
    ).toEqual({ host: '100.101.102.103', port: 8139 });
    expect(
      parsePairLink('rockit://pair?h=evil.example.com&c=K7QM3XPA'),
    ).toBeNull();
    expect(parsePairLink('rockit://pair?h=8.8.8.8&c=K7QM3XPA')).toBeNull();
    expect(parsePairLink('rockit://pair?h=umbrel.local&c=nope')).toBeNull();
    expect(
      parsePairLink('rockit://pair?h=umbrel.local&c=K7QM3XPA&k=short'),
    ).toBeNull();
    expect(parsePairLink('https://umbrel.local/?c=K7QM3XPA')).toBeNull();
  });

  it('pairs over HTTPS, trusting only the QR fingerprint', async () => {
    mockAnswer = () => reply(200, { id: 'd1', key: 'secret' });
    const paired = await pairWith(
      { host: 'umbrel.local', port: 8139 },
      'K7QM3XPA',
      'iPhone',
      PIN,
    );
    expect(paired).toEqual({ deviceId: 'd1', key: 'secret', pin: PIN });
    expect(mockCalls).toHaveLength(1);
    expect(mockCalls[0].url).toBe('https://umbrel.local:8139/phone/pair');
    expect(mockCalls[0].options.pin).toBe(PIN);
    expect(JSON.parse(String(mockCalls[0].options.body))).toEqual({
      code: 'K7QM3XPA',
      name: 'iPhone',
    });
  });

  it('with a typed code, learns the fingerprint once and keeps it', async () => {
    mockAnswer = url =>
      url.endsWith('/phone/hello')
        ? reply(200, { rockit: true })
        : reply(200, { id: 'd1', key: 'secret' });
    const paired = await pairWith(
      { host: 'umbrel.local', port: 8139 },
      'K7QM3XPA',
      'iPhone',
      null,
    );
    expect(mockCalls.map(c => c.options.pin)).toEqual(['', PIN]);
    expect(paired.pin).toBe(PIN);
  });

  it('explains a wrong code, a stranger and a different Rock', async () => {
    const at = { host: 'umbrel.local', port: 8139 };
    mockAnswer = () => reply(403, { error: 'code' });
    await expect(pairWith(at, 'K7QM3XPA', 'x', PIN)).rejects.toMatchObject({
      kind: 'code',
    });
    mockAnswer = () => reply(200, { hello: 'world' });
    await expect(pairWith(at, 'K7QM3XPA', 'x', null)).rejects.toMatchObject({
      kind: 'notRockIt',
    });
    mockAnswer = () =>
      Promise.reject(Object.assign(new Error('x'), { code: 'pin' }));
    await expect(pairWith(at, 'K7QM3XPA', 'x', PIN)).rejects.toMatchObject({
      kind: 'pin',
    });
  });

  it('sends the key and notices when the iPhone was removed', async () => {
    const at = { host: 'umbrel.local', port: 8139 };
    mockAnswer = () =>
      reply(200, { ...ready, privacy: { mode: 'private', inbound: false } });
    const status = await fetchStatus(at, 'secret', PIN);
    expect(mockCalls[0].url).toBe('https://umbrel.local:8139/phone/status');
    expect(mockCalls[0].options.pin).toBe(PIN);
    expect(
      (mockCalls[0].options.headers as Record<string, string>).Authorization,
    ).toBe('Bearer secret');
    expect(status.privacy).toEqual({ inbound: false });

    mockAnswer = () => reply(401, { error: 'unpaired' });
    await expect(fetchStatus(at, 'old', PIN)).rejects.toMatchObject({
      kind: 'unpaired',
    });
  });

  it('asks to pair again when the Rock has no fingerprint yet', async () => {
    await expect(
      fetchStatus({ host: 'umbrel.local', port: 8139 }, 'k', ''),
    ).rejects.toMatchObject({ kind: 'unpaired' });
    expect(mockCalls).toHaveLength(0);
  });

  it('stops at "not paired" instead of trying the next address', async () => {
    const rock = parseRock(
      JSON.stringify({ home: '192.168.1.20', away: '100.101.102.103' }),
    )!;
    const seen: string[] = [];
    await expect(
      checkRock(rock, 'k', async a => {
        seen.push(a.host);
        throw new RockError('Removed', 'unpaired');
      }),
    ).rejects.toMatchObject({ kind: 'unpaired' });
    expect(seen).toEqual(['192.168.1.20']);
  });
});

// 10 Dec 2026, 12:00 UTC: the same day in every time zone near Europe.
const DEC10 = Date.UTC(2026, 11, 10, 12) / 1000;
const stop = (over: Record<string, unknown> = {}) => ({
  stopHeight: 3660343,
  blocksLeft: 5000,
  by: DEC10 - 86400,
  around: DEC10,
  warn: true,
  soon: true,
  ...over,
});

describe('the Zakura stop (Rock it 0.3.21 and newer)', () => {
  it('writes dates as "10 Dec"', () => {
    expect(shortDate(DEC10)).toBe('10 Dec');
    expect(shortDate(Date.UTC(2027, 8, 3, 12) / 1000)).toBe('3 Sep');
  });

  it('reads the update part, or null', () => {
    expect(parseStatus(ready)?.update).toBeNull();
    expect(parseStatus({ ...ready, update: null })?.update).toBeNull();
    expect(parseUpdate({ stopHeight: 'x', blocksLeft: 1 })).toBeNull();
    expect(parseUpdate(stop())).toMatchObject({
      stopHeight: 3660343,
      around: DEC10,
      warn: true,
      soon: true,
    });
    // 0.3.21 sent no "around": "by" stands in.
    expect(parseUpdate(stop({ around: undefined }))?.around).toBe(
      DEC10 - 86400,
    );
  });

  it('ready with no update: nothing extra', () => {
    const h = hero(parseStatus({ ...ready, update: null }));
    expect(h).toMatchObject({ plate: 'SYNCED', tone: 'ok', notice: null });
  });

  it('ready with an update further off than 14 days: nothing extra', () => {
    const s = { ...ready, update: stop({ warn: false, soon: false }) };
    expect(hero(parseStatus(s)).notice).toBeNull();
  });

  it('ready, update within 14 days: one calm line', () => {
    const s = { ...ready, update: stop({ soon: false }) };
    const h = hero(parseStatus(s));
    expect(h).toMatchObject({ plate: 'SYNCED', tone: 'ok' });
    expect(h.notice).toEqual({
      title: '',
      text: "Node update follows. Zakura's next version is expected before 10 Dec; Rock it will update when it's out.",
    });
  });

  it('ready, update within 48 hours: short break ahead', () => {
    const s = parseStatus({ ...ready, update: stop() })!;
    expect(hero(s).notice).toEqual({
      title: 'Short break ahead',
      text: 'Your node takes a short break around 10 Dec until its update arrives. Wallets that use this node can use a public server through Tor in the meantime.',
    });
    expect(summarize(s).headline).toBe('Short break ahead');
  });

  it('phase update: paused, funds safe', () => {
    const s = parseStatus({
      ...ready,
      phase: 'update',
      node: { ...ready.node, height: 3660343 },
      update: stop({ blocksLeft: 0 }),
    })!;
    const h = hero(s);
    expect(h).toMatchObject({
      plate: 'PAUSED',
      value: 'Paused',
      status: 'Paused',
      tone: 'busy',
    });
    expect(h.notice?.text).toBe(
      'Waiting for the Zakura update. Your node takes a short break at block 3,660,343 until its update arrives; when Zecky Rock it shows an update in the Umbrel App Store, install it. Wallets can use a public server through Tor in the meantime. Your funds are safe.',
    );
    expect(summarize(s).headline).toBe('Paused');
  });

  it('phase update with the node down: still paused, not offline', () => {
    const s = parseStatus({
      ...ready,
      phase: 'update',
      node: { reachable: false },
      walletServer: { open: false, port: 8137, height: null },
      update: stop({ blocksLeft: 0 }),
    })!;
    expect(s).not.toBeNull();
    expect(hero(s)).toMatchObject({ plate: 'PAUSED', tone: 'busy' });
    expect(tiles(s)[1].text).toBe('–');
  });

  it('phase update without an update part: no block number', () => {
    const s = parseStatus({ ...ready, phase: 'update', update: null })!;
    expect(hero(s).notice?.text).toMatch(
      /^Waiting for the Zakura update\. Your node takes a short break until/,
    );
  });

  it('phase paused: both heights, Wallets tile says Paused', () => {
    const s = parseStatus({
      ...ready,
      phase: 'paused',
      walletServer: { open: true, port: 8137, height: 3519990 },
    })!;
    const h = hero(s);
    expect(h).toMatchObject({
      plate: 'PAUSED',
      value: 'Wallets paused',
      status: 'Wallets paused',
      tone: 'busy',
    });
    expect(h.notice?.text).toBe(
      'Your node is at block 3,520,104, but the wallet server stopped at 3,519,990. Wallets that use your Rock see old data. Restart Zecky Rock it; if it stays, look for a Rock it update.',
    );
    expect(tiles(s)[2].text).toBe('Paused');
  });

  it('phase paused without a wallet height', () => {
    const s = parseStatus({ ...ready, phase: 'paused' })!;
    expect(hero(s).notice?.text).toMatch(
      /^Your node is at block 3,520,104, but the wallet server stopped\. /,
    );
  });

  it('an unknown future phase: calm, never "not Rock it"', async () => {
    const s = parseStatus({ ...ready, phase: 'party' })!;
    expect(s.phase).toBe('party');
    expect(hero(s)).toMatchObject({
      plate: 'NEW',
      line: "Rock it reports a state this app doesn't know yet; update the app",
      status: 'Update the app',
    });
    mockAnswer = () => reply(200, { ...ready, phase: 'party' });
    const got = await fetchStatus(
      { host: '192.168.1.20', port: 8139 },
      'key',
      PIN,
    );
    expect(got.phase).toBe('party');
  });

  it('phase update over the wire: no "not Rock it" error', async () => {
    mockAnswer = () =>
      reply(200, {
        ...ready,
        phase: 'update',
        update: stop({ blocksLeft: 0 }),
      });
    const got = await fetchStatus(
      { host: '192.168.1.20', port: 8139 },
      'key',
      PIN,
    );
    expect(got.phase).toBe('update');
  });
});
