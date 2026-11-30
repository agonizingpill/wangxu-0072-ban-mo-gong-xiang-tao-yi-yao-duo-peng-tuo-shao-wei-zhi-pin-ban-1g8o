CREATE TABLE loading_permits (
    code text PRIMARY KEY, study text NOT NULL UNIQUE REFERENCES placement_studies(code),
    slot text NOT NULL REFERENCES firing_slots(code), signed_by text NOT NULL REFERENCES users(username)
);
CREATE TABLE reserved_shelves (
    slot text NOT NULL REFERENCES firing_slots(code), shelf text NOT NULL,
    ware text NOT NULL UNIQUE REFERENCES consignments(code),
    permit text NOT NULL REFERENCES loading_permits(code), PRIMARY KEY(slot,shelf)
);
CREATE TABLE live_loads (
    slot text NOT NULL, shelf text NOT NULL,
    pieces integer NOT NULL CHECK(pieces>0),
    witness_ref text NOT NULL UNIQUE, loaded_by text NOT NULL REFERENCES users(username),
    PRIMARY KEY(slot,shelf), FOREIGN KEY(slot,shelf) REFERENCES reserved_shelves(slot,shelf)
);
CREATE TABLE firing_cards (
    slot text PRIMARY KEY REFERENCES firing_slots(code), card_ref text NOT NULL UNIQUE,
    acknowledged_by text NOT NULL REFERENCES users(username)
);
