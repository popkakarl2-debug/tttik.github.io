CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    first_name TEXT NOT NULL DEFAULT '',
    last_name TEXT NOT NULL DEFAULT '',
    username TEXT,
    is_bot INTEGER NOT NULL DEFAULT 0,
    is_premium INTEGER NOT NULL DEFAULT 0,
    registered_at INTEGER NOT NULL,
    last_seen INTEGER NOT NULL DEFAULT 0,
    gender TEXT NOT NULL DEFAULT 'м',
    city TEXT,
    birthday TEXT,
    birthday_mode TEXT NOT NULL DEFAULT 'всё',
    about TEXT,
    motto TEXT,
    profile_open INTEGER NOT NULL DEFAULT 1,
    achievements_open INTEGER NOT NULL DEFAULT 1,
    bag_open INTEGER NOT NULL DEFAULT 0,
    online_mode TEXT NOT NULL DEFAULT 'частично',
    candy INTEGER NOT NULL DEFAULT 0,
    coins INTEGER NOT NULL DEFAULT 0,
    gold INTEGER NOT NULL DEFAULT 0,
    donate INTEGER NOT NULL DEFAULT 0,
    stars_bag INTEGER NOT NULL DEFAULT 0,
    star_tax_at INTEGER NOT NULL DEFAULT 0,
    star_rep INTEGER NOT NULL DEFAULT 0,
    farm_at INTEGER NOT NULL DEFAULT 0,
    farm_idle_since INTEGER NOT NULL DEFAULT 0,
    transfers TEXT NOT NULL DEFAULT 'all',
    safe_stars INTEGER NOT NULL DEFAULT 0,
    safe_reg INTEGER NOT NULL DEFAULT 0,
    safe_on INTEGER NOT NULL DEFAULT 1,
    ex_notify INTEGER NOT NULL DEFAULT 0,
    own_user INTEGER,
    own_changed INTEGER NOT NULL DEFAULT 0,
    will_to INTEGER,
    citizen_chat INTEGER,
    citizen_visible INTEGER NOT NULL DEFAULT 1,
    is_scam INTEGER NOT NULL DEFAULT 0,
    is_spam INTEGER NOT NULL DEFAULT 0,
    rp_notify INTEGER NOT NULL DEFAULT 1,
    reply_notify INTEGER NOT NULL DEFAULT 0,
    bound_chat INTEGER
);
CREATE INDEX IF NOT EXISTS users_username ON users(username COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS chats (
    chat_id INTEGER PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    username TEXT,
    code TEXT UNIQUE,
    created_at INTEGER NOT NULL,
    creator_id INTEGER,
    members INTEGER NOT NULL DEFAULT 0,
    premium_until INTEGER NOT NULL DEFAULT 0,
    coins INTEGER NOT NULL DEFAULT 0,
    candy_box INTEGER NOT NULL DEFAULT 0,
    link TEXT,
    is_forum INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS chat_settings (
    chat_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (chat_id, key)
);

CREATE TABLE IF NOT EXISTS chat_members (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    rank INTEGER NOT NULL DEFAULT 0,
    rank_by INTEGER,
    rank_at INTEGER,
    msg_count INTEGER NOT NULL DEFAULT 0,
    first_seen INTEGER NOT NULL,
    last_msg_at INTEGER NOT NULL DEFAULT 0,
    in_chat INTEGER NOT NULL DEFAULT 1,
    nick TEXT,
    title TEXT,
    tag TEXT,
    welcomed INTEGER NOT NULL DEFAULT 0,
    added_by INTEGER,
    citizen INTEGER NOT NULL DEFAULT 0,
    vip_until INTEGER NOT NULL DEFAULT 0,
    vip_emoji TEXT,
    plus INTEGER NOT NULL DEFAULT 0,
    stars INTEGER NOT NULL DEFAULT 0,
    coins_in INTEGER NOT NULL DEFAULT 0,
    show_online INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, user_id)
);
CREATE INDEX IF NOT EXISTS members_rank ON chat_members(chat_id, rank);

CREATE TABLE IF NOT EXISTS rank_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    by_id INTEGER NOT NULL,
    old_rank INTEGER NOT NULL,
    new_rank INTEGER NOT NULL,
    at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS personal_access (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    allowed INTEGER NOT NULL,
    PRIMARY KEY (chat_id, user_id, key)
);

CREATE TABLE IF NOT EXISTS access_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    by_id INTEGER NOT NULL,
    old_rank INTEGER,
    new_rank INTEGER,
    at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS warns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    by_id INTEGER NOT NULL,
    reason TEXT,
    created_at INTEGER NOT NULL,
    expires_at INTEGER
);
CREATE INDEX IF NOT EXISTS warns_user ON warns(chat_id, user_id);

CREATE TABLE IF NOT EXISTS bans (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    by_id INTEGER NOT NULL,
    reason TEXT,
    created_at INTEGER NOT NULL,
    until INTEGER,
    PRIMARY KEY (chat_id, user_id)
);

CREATE TABLE IF NOT EXISTS mutes (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    by_id INTEGER NOT NULL,
    reason TEXT,
    created_at INTEGER NOT NULL,
    until INTEGER,
    PRIMARY KEY (chat_id, user_id)
);

CREATE TABLE IF NOT EXISTS triggers (
    chat_id INTEGER NOT NULL,
    event TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    actions TEXT NOT NULL,
    PRIMARY KEY (chat_id, event)
);

CREATE TABLE IF NOT EXISTS msg_daily (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    day INTEGER NOT NULL,
    cnt INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, user_id, day)
);

CREATE TABLE IF NOT EXISTS msg_hourly (
    chat_id INTEGER NOT NULL,
    hour INTEGER NOT NULL,
    cnt INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, hour)
);

CREATE TABLE IF NOT EXISTS user_hours (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    hour INTEGER NOT NULL,
    cnt INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, user_id, hour)
);

CREATE TABLE IF NOT EXISTS invites (
    chat_id INTEGER NOT NULL,
    inviter_id INTEGER NOT NULL,
    invited_id INTEGER NOT NULL,
    at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS invites_chat ON invites(chat_id, inviter_id, at);

CREATE TABLE IF NOT EXISTS leaves (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS grids (
    grid_id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS grid_chats (
    grid_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL PRIMARY KEY,
    hidden INTEGER NOT NULL DEFAULT 0,
    description TEXT
);

CREATE TABLE IF NOT EXISTS grid_roles (
    grid_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    PRIMARY KEY (grid_id, user_id)
);

CREATE TABLE IF NOT EXISTS grid_punish (
    grid_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    by_id INTEGER NOT NULL,
    at INTEGER NOT NULL,
    PRIMARY KEY (grid_id, user_id, kind)
);

CREATE TABLE IF NOT EXISTS subs (
    follower_id INTEGER NOT NULL,
    target_id INTEGER NOT NULL,
    PRIMARY KEY (follower_id, target_id)
);

CREATE TABLE IF NOT EXISTS awards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    by_id INTEGER NOT NULL,
    degree INTEGER NOT NULL,
    text TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER
);

CREATE TABLE IF NOT EXISTS award_givers (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    max_degree INTEGER NOT NULL,
    PRIMARY KEY (chat_id, user_id)
);

CREATE TABLE IF NOT EXISTS clans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    owner_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    description TEXT,
    closed INTEGER NOT NULL DEFAULT 0,
    coins INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS clan_members (
    clan_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (clan_id, user_id)
);

CREATE TABLE IF NOT EXISTS clan_bans (
    clan_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (clan_id, user_id)
);

CREATE TABLE IF NOT EXISTS clubs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    owner_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    description TEXT,
    closed INTEGER NOT NULL DEFAULT 0,
    open_call INTEGER NOT NULL DEFAULT 0,
    coins INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS club_members (
    club_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    main INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (club_id, user_id)
);

CREATE TABLE IF NOT EXISTS club_bans (
    club_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (club_id, user_id)
);

CREATE TABLE IF NOT EXISTS invitations (
    kind TEXT NOT NULL,
    target_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (kind, target_id, user_id)
);

CREATE TABLE IF NOT EXISTS relations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    a_id INTEGER NOT NULL,
    b_id INTEGER NOT NULL,
    xp INTEGER NOT NULL DEFAULT 0,
    hp INTEGER NOT NULL DEFAULT 100,
    active INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    ended_at INTEGER,
    main_a INTEGER NOT NULL DEFAULT 0,
    main_b INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS relation_log (
    relation_id INTEGER NOT NULL,
    actor_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS proposals (
    kind TEXT NOT NULL,
    chat_id INTEGER NOT NULL,
    from_id INTEGER NOT NULL,
    to_id INTEGER NOT NULL,
    at INTEGER NOT NULL,
    PRIMARY KEY (kind, chat_id, from_id, to_id)
);

CREATE TABLE IF NOT EXISTS marriages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    a_id INTEGER NOT NULL,
    b_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    bonus_seconds INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    ended_at INTEGER,
    rating INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS bookmarks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    num INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    message_id INTEGER NOT NULL,
    body TEXT,
    hidden INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    media TEXT,
    by_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS timers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    fire_at INTEGER NOT NULL,
    command TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    currency TEXT NOT NULL,
    delta INTEGER NOT NULL,
    note TEXT NOT NULL,
    at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ledger_user ON ledger(user_id, currency, at);

CREATE TABLE IF NOT EXISTS checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    owner_id INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    for_user INTEGER,
    used_by INTEGER,
    status TEXT NOT NULL DEFAULT 'open',
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS bonus_stock (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    qty INTEGER NOT NULL DEFAULT 0,
    until INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, user_id, kind)
);

CREATE TABLE IF NOT EXISTS anon_bans (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (chat_id, user_id)
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    side TEXT NOT NULL,
    price INTEGER NOT NULL,
    qty INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    price INTEGER NOT NULL,
    qty INTEGER NOT NULL,
    buyer_id INTEGER NOT NULL,
    seller_id INTEGER NOT NULL,
    at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS price_alerts (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    price INTEGER NOT NULL,
    PRIMARY KEY (chat_id, user_id, price)
);

CREATE TABLE IF NOT EXISTS duels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    a_id INTEGER NOT NULL,
    b_id INTEGER,
    bet INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'wait',
    data TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS game_stats (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    game TEXT NOT NULL,
    gold INTEGER NOT NULL DEFAULT 0,
    wins INTEGER NOT NULL DEFAULT 0,
    draws INTEGER NOT NULL DEFAULT 0,
    losses INTEGER NOT NULL DEFAULT 0,
    gold_delta INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, user_id, game, gold)
);

CREATE TABLE IF NOT EXISTS rp_custom (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    is_global INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    emoji TEXT NOT NULL,
    text TEXT NOT NULL,
    grammar_case TEXT
);

CREATE TABLE IF NOT EXISTS ships (
    chat_id INTEGER NOT NULL,
    maker_id INTEGER NOT NULL,
    a_id INTEGER NOT NULL,
    b_id INTEGER NOT NULL,
    votes INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (chat_id, maker_id, a_id, b_id)
);

CREATE TABLE IF NOT EXISTS ship_optout (
    user_id INTEGER PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    from_id INTEGER NOT NULL,
    target_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    reason TEXT,
    sink_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    done INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS giveaways (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    owner_id INTEGER NOT NULL,
    winners INTEGER NOT NULL DEFAULT 1,
    cap INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'button',
    channel TEXT,
    message_id INTEGER,
    target_chat INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    ticket_price INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'candy',
    recent INTEGER NOT NULL DEFAULT 0,
    only_vip INTEGER NOT NULL DEFAULT 0,
    min_stars INTEGER NOT NULL DEFAULT 0,
    no_mods INTEGER NOT NULL DEFAULT 0,
    prize TEXT,
    ends_at INTEGER NOT NULL,
    seed TEXT,
    result TEXT
);

CREATE TABLE IF NOT EXISTS giveaway_tickets (
    giveaway_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    tickets INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (giveaway_id, user_id)
);

CREATE TABLE IF NOT EXISTS catalog (
    chat_id INTEGER PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'pending',
    description TEXT,
    categories TEXT NOT NULL DEFAULT '',
    show_mods INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS votes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    target_id INTEGER,
    owner_id INTEGER NOT NULL,
    need INTEGER NOT NULL,
    min_rank INTEGER NOT NULL DEFAULT 0,
    message_id INTEGER,
    status TEXT NOT NULL DEFAULT 'open',
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS vote_ballots (
    vote_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    side INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (vote_id, user_id)
);

CREATE TABLE IF NOT EXISTS allowed_links (
    chat_id INTEGER NOT NULL,
    link TEXT NOT NULL,
    PRIMARY KEY (chat_id, link)
);

CREATE TABLE IF NOT EXISTS join_log (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS transfer_rules (
    user_id INTEGER NOT NULL,
    from_id INTEGER NOT NULL,
    allowed INTEGER NOT NULL,
    PRIMARY KEY (user_id, from_id)
);

CREATE TABLE IF NOT EXISTS business (
    user_id INTEGER PRIMARY KEY,
    conn_id TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    flags TEXT NOT NULL DEFAULT 'scam,spam,new,inactive'
);

CREATE TABLE IF NOT EXISTS business_seen (
    owner_id INTEGER NOT NULL,
    peer_id INTEGER NOT NULL,
    PRIMARY KEY (owner_id, peer_id)
);

CREATE TABLE IF NOT EXISTS inline_claims (
    nonce TEXT PRIMARY KEY,
    sender_id INTEGER NOT NULL,
    taker_id INTEGER NOT NULL,
    currency TEXT NOT NULL,
    amount INTEGER NOT NULL,
    at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);
