# Fleet Budget Requirements

## Overview

These requirements replace hand-kept budget notes, hand-edited budget configuration, and the single straight line with one record store for the operator's pacing and cost rules, one honest reading of each pool's window, and a watch that tells the right agents in time.
The [Fleet Budget](fleet-budget.md) specification describes how each requirement is met.

## Budget Records and Watch Requirements

Each requirement keeps its `R-FLEET` number, which other documents and tests cite.

### R-FLEET-101: Budget Rules Live in One Append-Only Record Store

The fleet SHALL keep every budget rule as a record in one store that only the budget command writes.
A rule is a target, one day's target, a hard cap, a ceiling, a grant, a hold, or a cost hint, and its record SHALL name the pool, the kind, the value where the kind has one, the scope, the expiry where it has one, the source, who set it, when it was set, and the record it supersedes.
A record SHALL NOT be edited or deleted after it is written, and a change SHALL be a new record that supersedes the old one, so the store is the history.

Rationale: Pacing rules kept as comments in a hand-edited file, in notes, and in memory lose their source and their history, and a rule that cannot be traced to the operator's words cannot be checked.

### R-FLEET-102: A Record Carries the Operator's Words

A record SHALL carry, as its source, the operator's words and the date they were given, verbatim, or SHALL be marked as the quartermaster's own call.
The source date SHALL accept `today`, `yesterday`, and a timestamp cut to its date, each with a Note.
The quartermaster's own call SHALL be allowed only for a hold, a cost hint, a grant on a pool that is not a money pool, and a target, ceiling, or today's target that moves the line by no more than the small-adjustment limit of R-FLEET-031.

Rationale: The operator relays rules and does not edit budget configuration, so the quoted words are the evidence, and a small call needs no quotation.

### R-FLEET-103: Only the Quartermaster or the Operator Records

The budget command SHALL accept a record only from a caller outside any herdr pane, which is the operator, or from the quartermaster's own pane, and SHALL refuse every other caller.
A hard cap, and any target, one day's target, ceiling, or grant on a money pool such as paid extra usage, API credit, or a plan, SHALL be accepted only from the operator.
The refusal and the guard SHALL be those of R-FLEET-098.

Rationale: Money and hard caps are the operator's, and a seat that could record its own budget would remove the limit the record applies.

### R-FLEET-104: Records Expire and Are Shown

A record SHALL stop applying when its expiry passes, with no one needed to remove it.
Every quartermaster check-in and every budget pace result SHALL list the active records, each with its expiry.

Rationale: A grant or hold that is forgotten keeps spending or blocking, and a rule the quartermaster cannot see in its check-in is a rule it will not apply.

### R-FLEET-105: Targets Above 100 Are Supported Everywhere

A pool's target, day line, projection, and usage reading SHALL accept and report values above 100 percent, and SHALL NOT limit them to 100.

Rationale: A target such as 100.5 or 101 spends the last allowance before a reset, and a clamp at 100 hides it.

### R-FLEET-106: A Pool's Window Carries the Vendor's Reset

Each pool SHALL have a window with the start and reset time that the pool's own meter reports.
Every reading SHALL be checked against the pool's expected window length and against the previous reading, and a window that does not match SHALL raise an alarm to the quartermaster.

Rationale: Pace against the wrong window reads a pool as over or behind when it is neither, and several pools move their reset with the plan.

### R-FLEET-107: A Pool Whose Meter is Stale or Unknown is Loud

A pool whose meter cannot be read, or whose last reading is stale, SHALL stay in every check-in and every watch run, marked stale or unknown with its last good reading and its age.
The first such run of a day, and the first run that recovers, SHALL be reported to the quartermaster.
A pool SHALL NOT be dropped, and its usage SHALL NOT be taken as zero.

Rationale: A meter that fails silently leaves the pool unwatched while it is spent, and a pool that disappears from a report reads as a pool that is fine.

### R-FLEET-108: Day Lines Rebase at Midnight and Follow Waking Hours

Each day's line for a pool SHALL start from the pool's actual usage at local midnight and end at the day's share of the pool's target, and its slope SHALL follow the hours outside the configured quiet hours, so a pool is not read as behind at the start of a morning.

Rationale: A line fixed at the start of the window carries every earlier miss forward and reads the quiet hours as idle time.

### R-FLEET-109: Projections Respect Whole-Percent Steps

A projection of a pool's usage SHALL be a range from a rate measured over the most recent three hours, widened by the meter's step, and SHALL NOT come from the change between two readings.
A pool with less than three hours of history SHALL project from the history it has, say so, and report the projection as unknown when that history is under one hour.

Rationale: A meter that moves in whole percents makes a single step look like a surge or a stall.

### R-FLEET-110: A Five-Minute Watch Alerts Once per Day and Records Delivery

A watch SHALL read every pool at most every five minutes, SHALL send a STOP to the seats on a pool once per day when the pool reaches the day's target, and SHALL send a BREACH to the quartermaster and the operator when it passes the target by a margin or passes a hard cap.
A STOP SHALL cover workers and routine subagents only and SHALL say that captains' coordination and the quartermaster's work are not stopped.
A day that begins at or over the day's target SHALL send no STOP, since the pool is already paused.
The watch SHALL record the outcome of every delivery, retry a blocked delivery, and log each alert with who was prompted and who relays.

Rationale: A check that runs hourly cannot catch an overshoot of a few minutes, and a stop that reaches coordination hides the very reports needed to recover.

### R-FLEET-111: A Jump in Usage is Alerted

When a pool's usage rises by more than a configured number of points between two watch readings, the watch SHALL alert the quartermaster and the captain of each seat that could have caused it.

Rationale: A single seat can burn a day's allowance between two hourly checks.

### R-FLEET-112: A Pool Used Only for Coordination Gets a Floor Report

For a pool marked as used only for coordination, the watch SHALL NOT send a STOP, and SHALL send the quartermaster one report per day of the usage, the day's target, and the projected usage that coordination alone reaches.
A BREACH on such a pool SHALL come only from a hard cap.

Rationale: A stop that cannot be obeyed without ending coordination only adds traffic, and the quartermaster needs the floor to decide.

### R-FLEET-113: A Money Pool is Tracked as an Amount

A pool of credit or other money SHALL be tracked as an amount in its own unit, with a budget, and the watch SHALL alert the quartermaster at each configured share of that budget and SHALL send a stop at the budget.

Rationale: Credit that does not roll over is spent in full, and an amount needs thresholds where a percent needs a line.

### R-FLEET-114: An Early or Free Reset is Detected

When a pool's window starts before the previous reset time, the watch SHALL report an early reset to the quartermaster the same run, with the pool's usage at that moment.
A reset of a pool with no usage SHALL NOT be reported (R-FLEET-204).

Rationale: A reset that comes early or free gives back an allowance that is lost if it is not spent before the next one.

### R-FLEET-115: Cost Hints Are Shown When a Seat is Offered

A cost hint SHALL give the usage a seat of a model and effort spends on a pool in an hour, and the notional work gate SHALL show the matching hint, or a hint learned from past burn checks, when it answers for a seat.

Rationale: The cost of one action differs by a large factor between models on the same pool, and a captain that does not see it cannot size a seat.

### R-FLEET-116: Budget Reuses the Existing Mechanisms

Budget tracking SHALL read pools through the meter reader, keep its audit trail in the fleet event log, deliver every message through the existing sender and inbox paths, and leave the decision of whether to open a notional cloud seat to the notional work gate.
The watch SHALL NOT open or close a seat.

Rationale: A second reader, log, or delivery path would disagree with the first, and an alert is not a decision to open or close a seat.

### R-FLEET-117: A Pool's Meter Command is Limited to an Allowlist

The quartermaster SHALL set a pool's meter command only to an executable on a fixed allowlist shipped in the skill, which holds the skill's own meter readers and the supported vendor command-line tools, with arguments checked against that executable's known switches.
Any other meter command SHALL be set only by the operator, and every change of a meter command SHALL be appended to the quartermaster's event log.

Rationale: A meter command is run as the user on every tick, so a caller that could name any command could run anything, and a short list of known readers keeps the quartermaster's budget tool from becoming a way to run arbitrary code.

### R-FLEET-188: A Target May Be Due Before the Reset

A target or ceiling SHALL accept a time by which it is due, either fixed or counted from the start of the pool's window, and the day lines SHALL reach the target by that time and hold it until the reset.
A due time counted from the window's start SHALL apply to each later window without a new record.

Rationale: A window that ends early loses whatever an even line had left for its last days.

### R-FLEET-189: A Pool Always Has a Stop Line

A pool with a readable meter and a percent target SHALL have a line that can raise a STOP, also while its window has not started or its reported times do not match the pool's window.

Rationale: A vendor that starts a window at first use, or moves its reset, would otherwise leave the pool unwatched.

### R-FLEET-190: A Stop Reaches Every Coordinator of the Pool

A STOP SHALL reach the working seats that spend the pool, found by name or by the agent kind herdr reports, and every coordinator the pool names, whether or not a seat on the pool is working.
A coordinator SHALL NOT be stopped as a worker.

Rationale: A seat is often named for its task, and a lead who is not told of a stop opens new seats on a stopped pool.

### R-FLEET-191: One Day's Line Can Be Set

The operator SHALL be able to set one day's target for a pool without changing the window's target, and the next day's line SHALL start from the usage reached.

Rationale: "Up to 83 today" is neither a new target for the window nor a hard cap.

### R-FLEET-192: The Watch Can Be Compared Before It Takes Over

The watch SHALL be able to run a tick that shows every alert and recipient and sends none.
That run MAY record the readings it takes, and SHALL NOT change which alerts the next live tick sends.

Rationale: Two live watchers send every stop twice, and turning the old one off first leaves the new one untested.

### R-FLEET-193: A Pool Without a Running Watch is Reported

The setup check SHALL report a fleet whose policy declares budget pools and which has no active budget watch timer.

Rationale: A declared pool with no watch looks guarded and is not.

### R-FLEET-196: A Free Reset Still Available is Reported

A pool's meter MAY report the free resets the account can still apply and whether one can be applied now, and every check-in SHALL show them for the pool.
The watch SHALL tell the quartermaster once per window when a reset can be applied and the pool is at or near its limit or is projected to reach it before the reset, and once per day while an available reset is within a configured number of days of its expiry.

Rationale: A free reset that is not applied before it expires is lost, and checking each vendor by hand every day is a chore that gets skipped.

### R-FLEET-197: A Paid Overage Stop Can Quiet Every Seat

A pool, or its hard cap, SHALL be able to make its stop cover every seat on the pool, coordinators included, limiting them to landings, failures, and operator items.
An amount pool SHALL accept its own alert shares and a fixed amount at which the quartermaster is warned, and a record SHALL be able to expire at another pool's reset.

Rationale: Paid overage is often allowed only up to a small amount until the plan resets, and once it is spent even coordination costs money.

### R-FLEET-198: An Amount Pool to Be Spent in Full is Paced

An amount pool with a window and a target SHALL have a day line, a mark, a behind-pace flag, and projections in its own unit, alongside its cap stop.

Rationale: Credit that does not roll over is lost when it is not spent, and threshold alerts alone never say that spending is falling behind.

### R-FLEET-199: Each Window's and Day's Unused Share is Recorded

The watch SHALL record, at each reset of a pool's window, normal or early, how far the pool ended below its target, and at each local midnight how far it ended below the day's target, and every check-in SHALL show the last window's result for each pool.

Rationale: When unused quota counts as a miss, a shortfall kept in hand-written comments is lost and cannot be compared across windows.

### R-FLEET-200: A Pool Shared Outside the Fleet is Marked

A pool SHALL be able to be marked as shared with users outside the fleet.
For such a pool, learned cost hints SHALL NOT include its rises, a jump SHALL go only to the quartermaster when no member seat is working, and its stops and check-in entries SHALL say that its usage includes outside use.

Rationale: Outside use otherwise sends jumps to captains who did nothing, inflates cost hints, and makes a stop look like the fleet's own doing.

### R-FLEET-201: A Model Limit That Starts Billing is Alerted

A pool SHALL be able to name the models it limits and the money pool that is charged once it runs out.
When it reaches its limit, the watch SHALL tell the quartermaster and the captains of the working seats on those models, once per window, naming the money pool now being charged.

Rationale: Seats left on a model whose included limit is spent keep working and quietly spend money with no stop.

### R-FLEET-202: Seat Start Honors Holds and Allowed Models

A hold SHALL be able to stand with no expiry until it is ended, and a pool SHALL be able to list the models and efforts every seat on it may use.
The seat start command SHALL refuse a seat on a held pool, or with a model or effort the pool does not allow, unless the operator overrides the refusal, in which case it SHALL warn and record the override.

Rationale: Rules such as "never start seats on this pool" bind directed seats too, and a rule nothing checks at seat start is broken without anyone noticing.

### R-FLEET-203: A Host With No Fleet Keeps a Budget

A quartermaster policy that holds only the quartermaster section and its budget SHALL be valid with no fleet, and the budget tool SHALL run records, the check-in, and the watch from it through the same lookup a fleet uses.

Rationale: Pools exist before any fleet does, and declaring them once in the quartermaster's policy lets later fleets refer to them by name.

### R-FLEET-204: A Reset With Nothing Used is Not Reported

The watch SHALL report an early reset only when the pool's usage before it is above zero, and SHALL otherwise take the new window without any message.

Rationale: Some vendors move an unused pool's reset time on every reading, and a reset that frees nothing is noise.

### R-FLEET-205: A Meter is Reported Down Only After Repeated Failures

The watch SHALL report a pool's meter down only after a set number of failed reads in a row, and SHALL report it up only after it reported it down.

Rationale: One failed read, such as a timeout under load, is common and clears itself, and a report that the meter is up with no report that it was down wakes a coordinator for nothing.

### R-FLEET-206: The Operator Sets Each Meter's Timeout

The operator SHALL be able to set how long the watch waits for each pool's meter.

Rationale: One meter can be slower than the others under load.

### R-FLEET-219: A Slow Agent Kind Sets its Pool's Default Meter Timeout

When a pool does not set its meter timeout and every member of the pool names the same agent kind, the watch SHALL wait for that kind's default meter timeout when the kind has one, and for 10 seconds otherwise.

Rationale: Some vendors' usage tools take tens of seconds, so a single fleet-wide default either cuts them off or waits too long for the fast ones.

### R-FLEET-216: A Failed Tick Keeps a Pool's Outage Open

When a pool's tick fails before its alerts are queued, the watch SHALL save that pool's state as it was before the tick, so a pool marked down stays marked down and the next good tick reports it up.

Rationale: A tick that clears the down mark and then fails never sends the report that the meter is up, and the outage stays open for whoever was told it went down.

### R-FLEET-217: A Stopped Worker Finishes its Unit

By default, a budget stop SHALL tell each worker seat it reaches to finish its current unit, commit, gate, push, and report, take nothing new, and then close, while captains, coordinators, and the quartermaster get the stop as before.
A pool SHALL be able to choose an immediate stop for its worker seats instead, and the policy check SHALL refuse any other choice.

Rationale: A worker halted mid-unit leaves uncommitted or ungated work before its captain can pass on what to do, and a pool where any further spend is unacceptable still needs the immediate stop.
