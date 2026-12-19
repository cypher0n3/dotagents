# Work Log Requirements

## Overview

This document defines the requirements for the `work-log` skill: a stable, append-only log of what was done and learned, kept as one file per day, with commands to create, read, append to, and delete records.
The [Work Log](work-log.md) specification describes how these requirements are met.
Its requirements for tolerant arguments, command input, retried adds, and file repair stay in the [Agent Fleet Coordination Requirements](agent-fleet-requirements.md) and the [Command Input Requirements](cli-input-requirements.md), and this document does not repeat them.

## Record Requirements

These requirements define what a record is and how it may change.

### R-WORKLOG-001: Append-Only Records

A work log record SHALL NOT change after it is written, except by appending to it, and each append SHALL carry its own timestamp.

### R-WORKLOG-002: Stable Identifiers

Each record SHALL have an identifier, unique with its day, that stays with it for the life of the log and is never reused in that day's file, even after the record is deleted.

### R-WORKLOG-003: Forced Deletes

Deleting a record, or the whole log, SHALL fail unless the `--force` switch is given.
The skill instructions SHALL require the user's explicit approval before any delete.

## Storage Requirements

These requirements define the files, who may change them, and how they are read.

### R-WORKLOG-004: Safe Shared File

The log SHALL be one YAML file changed only by its tool, with locked, atomic writes and validation before every write, so concurrent writers never lose each other's records.

### R-WORKLOG-005: Readable by People and Agents

The tool SHALL list, show, and export records, filtered by agent, task, time, and text, so that the user and agents can read the history without reading the file.

### R-WORKLOG-006: One File per Day

The log SHALL keep one file per day, in a folder per month under one work log root, chosen and created by the tool from the date in the root's time zone.
The only location a user SHALL be able to set is that root.
A user SHALL be able to set the root by command-line flag, environment variable, or configuration file, taken in that order before the defaults.

### R-WORKLOG-007: One Time Zone per Root

Each work log root SHALL have one time zone, which sets every day boundary under it, taken from the host's default time zone when the first work log under the root is created.
Each month folder name SHALL end with a code for that zone that does not change with daylight saving.
The zone SHALL change only by an explicit, forced command, and a change SHALL NOT rename or move any existing file.

## History Requirements

These requirements define how records from older sources are added to the log.

### R-WORKLOG-008: Marked Historical Backfill

The tool SHALL let a user add a record to the file of a past or current day, append-only, and every record added this way SHALL carry a mark, shown wherever the record is read, that it is history added after the fact and when it was added.
The tool SHALL refuse a future day.
The tool SHALL let the user give the time of day the record happened, and without one SHALL date the record at the start of the day.

Rationale: moving history from older records into the log must not make it read as if it were written on the day it describes.
