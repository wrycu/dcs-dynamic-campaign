# Talking on the radio

What you can say, and when. You need [SRS](http://dcssimpleradio.com), connected to the server's SRS. Without it, F10 > Other > Ground
and F10 > Other > Divert have the main ones.

**In every call:** who you're calling, then your callsign, then what you want: "Ground, Pontiac six one, request taxi". Your callsign is
the one on your kneeboard, not your name in DCS. Say its numbers one at a time. Plain, short calls work best.

## Ground

**Where:** the airfield's tower frequency, on your kneeboard and the TOWER preset. A few airfields don't have one; there it's text and F10 only.

### Before take-off

| When | Say |
|---|---|
| Ready to leave your stand | "Ground, Pontiac six one, ready to taxi" or "request taxi" |
| You want to know the runway | "Ground, Pontiac six one, which runway?" |
| You missed or forgot the directions | "Ground, Pontiac six one, say again" or "repeat taxi instructions" |
| You took a wrong turn | "Ground, Pontiac six one, I'm lost" or "where am I going?" |

### After landing

| When | Say |
|---|---|
| Clear of the runway and stopped | "Ground, Pontiac six one, request taxi" or "clear of the runway" |
| You missed or forgot the directions | "Ground, Pontiac six one, say again" |
| You took a wrong turn | "Ground, Pontiac six one, I'm lost" or "where am I going?" |

### Any time you're on the ground in your jet

| When | Say |
|---|---|
| Checking that it hears you | "Ground, Pontiac six one, radio check" |
| Ground told you something | "Copy, Pontiac six one", "wilco" or a readback, if you like: you don't have to |

### AI flights there

Within 15 nm of the airfield you also hear our AI flights on Ground's frequency: ready to taxi, rolling, inbound, on final and clear of the runway.
Listen for "final" before you take the runway. You can't talk to them, and they don't hear you.

## Ops: a new tasking in the air

**Where:** your flight's own frequency, the FLIGHT preset (channel 1; on the Viper, COMM 2's channel 1). Ops only comes up there when it has something for you, and leaves when that's over.
Anybody in the flight can answer, and the first answer counts. F10 > Other > Divert does the same.

| When | Say |
|---|---|
| Ops asks if you can take it, and you can | "Ops, Pontiac six one, accept", "affirm" or "wilco" |
| You can't, or don't want to | "Ops, Pontiac six one, decline", "negative" or "unable" |
| You missed it, or want to know where it is now | "Ops, Pontiac six one, say again" |
| You want the coordinates read out | "Ops, Pontiac six one, say coordinates" |
| You took it, but can't do it after all | "Ops, Pontiac six one, cancel tasking" or "give it back" |
| Checking that it hears you | "Ops, Pontiac six one, radio check" |

"Copy" or "roger" isn't a yes: Ops asks again. You have 3 minutes to answer. For 40 seconds after Ops has spoken you can leave out "Ops". Right
then, a plain "affirm" or "negative" to your wingman counts as an answer too.

Your package's push is on the package's frequency instead: see below.

## Our troops

**Where:** each battle has a frequency of its own. A CAS flight has it as its last preset, TROOPS, and on the kneeboard's COMMS page. When you accept a
divert to troops in contact, Ops reads it out: tune it by hand. Anybody can listen in.

They wait for you to check in, from up to 20 nm. Then they say where the enemy is from them, and keep you told: that they saw your attack go in, that the
enemy has stopped or is turning back, that they're losing or can't hold. You get it all as text too. If you come within 4 nm without a word, they ask, once,
whether you're there for them. If you hit them, you hear "cease fire" there and on guard (243.0), and see it as text, checked in or not.

| When | Say |
|---|---|
| You're there to help | "Pontiac six one, on station" or "checking in" |
| They ask if you're there for them | "Affirm" |
| You missed their last call | "Say again" |
| You're leaving | "Pontiac six one, checking out" |
| Checking that they hear you | "Radio check" |

You can leave out the callsign if yours is the only flight around. Without SRS, a flight that was sent there has the same in F10 > Other > Troops. While
you're checked in, Ops won't ask you to go anywhere else.

## Your package

**Where:** the package's frequency, the PACKAGE preset (channel 2, which a second UHF radio has on 1 too, to start on; on the Viper, COMM 1's channel 1).

Ops tells everybody there when the package waits for a late flight, with each player flight's new push time, when one's left behind, and each player flight
"push" when it's time. The AI flights say when they're holding at the rendezvous, and when they push. In the fight:

| You hear | It means |
|---|---|
| "Uzi four one, magnum, SA six" | It has fired at a radar |
| "Uzi four one, engaging Fulcrum, bullseye zero four zero for sixty miles, one eight thousand feet, fox three" | It has started on enemy aircraft: which, where from the bullseye (magnetic) and how high. Only "engaging, fox three" if the frequency is busy (two messages or more in the last 20 s). "Fox three" is an active radar missile, "fox two" a heat-seeker, "fox one" a semi-active one |
| "Pontiac six one, Uzi four. SAM launch, S.A. six, zero three zero for eight miles, go defensive!" | A SAM was fired at you: the way to the site from you |
| "Pontiac six one, Uzi four. Missile launch, Fulcrum, zero three zero for twelve miles, break!" | An enemy aircraft fired at you: which, and the way to it |
| "Pontiac six one, go defensive!" (or "defend!", "missile launch, break!") | The same, from within 5 nm or on a busy frequency |
| "Uzi four two, SAM launch, S.A. six, defending" | A SAM was fired at them |
| "Uzi four, Uzi four two is down, one chute" | It was shot down. If none of the AI flights is left, Ops says it |

Don't count on the warnings: about 3 launches in 10 go unseen, and for the others an AI jet of your package has to be near enough to where it was fired from (20 nm for
a SAM, 15 nm for a radar missile, 8 nm for a heat-seeker) and not have it behind them. They warn only the players; with `ai_sam_warnings` and
`ai_missile_warnings` in the [settings](server.md) each other too, wingmen included. The log has every launch nobody called, and why. Nobody says what a missile hit.

| When | Say |
|---|---|
| You missed Ops's last call | "Ops, say again" |
| Checking that it hears you | "Ops, radio check" |

Ops stays for a minute after a call.

## The AWACS

**Where:** its own frequency, the AWACS preset, once you're in the air. Its callsign is on your kneeboard's support page: Magic, Wizard, Focus or Darkstar;
"Anyface" always works. It's there while our AWACS is on station; it says "sunrise" when it comes up. No AWACS up, no voice.

| When | Say |
|---|---|
| Who's out there? | "Magic, Pontiac six one, picture" |
| The nearest enemy to you | "Magic, Pontiac six one, bogey dope" |
| Friend or foe? | "Magic, Pontiac six one, declare, bullseye zero four zero, twenty-two" |
| Something has you on its radar | "Magic, Pontiac six one, spiked zero four zero" |
| The way to a tanker | "Magic, Pontiac six one, vector to tanker" |
| Checking that it hears you | "Magic, Pontiac six one, radio check" |

It warns you by itself of enemies closing on you, and gives a picture every 5 minutes. "Faded" means it's lost sight of somebody, not that they were shot down.
More: [SkyEye's guide for players](https://github.com/dharmab/skyeye/blob/main/docs/PLAYER.md).

## Nobody's listening yet

The tankers have DCS's own radio menu. So does the AWACS, besides its voice.
