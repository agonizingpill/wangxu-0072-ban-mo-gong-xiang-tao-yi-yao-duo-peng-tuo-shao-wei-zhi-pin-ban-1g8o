ALTER TABLE firing_slots ADD COLUMN original_setpoint_c integer;
UPDATE firing_slots SET original_setpoint_c = setpoint_c WHERE original_setpoint_c IS NULL;
ALTER TABLE firing_cards
    ADD COLUMN setpoint_c integer,
    ADD COLUMN soak_min integer,
    ADD COLUMN original_setpoint_c integer;

-- Every actual weighing event.  weigh_ref is the client supplied idempotency
-- key: a disconnected retry with the same reference must not be booked twice.
CREATE TABLE shelf_weighings (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slot text NOT NULL REFERENCES firing_slots(code),
    shelf text NOT NULL,
    permit text NOT NULL REFERENCES loading_permits(code),
    mass_g integer NOT NULL CHECK(mass_g > 0),
    weigh_ref text NOT NULL UNIQUE,
    recorded_by text NOT NULL REFERENCES users(username),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(slot, shelf) REFERENCES reserved_shelves(slot, shelf)
);

-- Last resolved setpoint for one kiln slot after its permitted shelves were weighed.
CREATE TABLE slot_forecasts (
    slot text PRIMARY KEY REFERENCES firing_slots(code),
    status text NOT NULL CHECK(status IN ('pending', 'ready', 'blocked')),
    reason text,
    setpoint_c integer CHECK(setpoint_c BETWEEN 800 AND 1300),
    soak_min integer,
    original_setpoint_c integer,
    computed_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE forecast_shelves (
    slot text NOT NULL REFERENCES slot_forecasts(slot) ON DELETE CASCADE,
    shelf text NOT NULL,
    mass_g integer NOT NULL CHECK(mass_g > 0),
    estimated_c double precision,
    within_required boolean,
    PRIMARY KEY(slot, shelf)
);

-- Weight and heat estimate frozen by the signed handoff card.
CREATE TABLE card_shelves (
    slot text NOT NULL REFERENCES firing_cards(slot) ON DELETE CASCADE,
    shelf text NOT NULL,
    ware text NOT NULL,
    mass_g integer NOT NULL CHECK(mass_g > 0),
    pieces integer NOT NULL CHECK(pieces > 0),
    estimated_c double precision NOT NULL,
    within_required boolean NOT NULL,
    PRIMARY KEY(slot, shelf)
);
