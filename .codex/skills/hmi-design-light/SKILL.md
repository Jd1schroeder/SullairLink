---
name: hmi-design-light
description: ISA-101 design rules for SullairLink HMIs, industrial dashboards, SCADA screens, alarms, trends, and operator displays.
---

# HMI Design for SullairLink

Apply these rules whenever designing, reviewing, or implementing the SullairLink dashboard.

## Safety and situation awareness

- Treat the HMI as a safety and operations tool first.
- The operator must be able to see what is happening, what it means, and what will happen next.
- Make communication failures, stale data, missing history, and invalid mappings immediately visible.
- Never expose a process-affecting command as a single-click action. This project is read-only unless explicitly changed.

## Display hierarchy

- Level 1 Overview: the entire compressor span of control, key values, communication state, alarm/fault state, and operating state. Keep it scannable and free of control actions.
- Level 2 Operating displays: routine operating values, relevant status, and alarms for one subsystem.
- Level 3 Detail displays: troubleshooting, register detail, interlocks, and diagnostic context.
- Level 4 Reference displays: register definitions, identity data, procedures, and raw diagnostic information.
- Critical displays and alarms should be reachable in one or two clicks; other displays in three clicks or fewer.

## Color and visual design

- Use neutral, unsaturated backgrounds; never use black or saturated backgrounds.
- Reserve red, amber, and other alarm emphasis exclusively for alarms and abnormal conditions.
- Color must not be the only indication; pair it with text, shape, brightness, or position.
- Normal operation should be visually quiet. Do not add blinking, flashing, gradients, or decorative animation.
- Use mixed case, readable labels, engineering units, and precision appropriate to the measurement.
- Test important states in grayscale and preserve contrast for color-blind users.

## Trends and data

- Show only trends with recorded numeric data; explain empty or unavailable history clearly.
- Use readable time labels, engineering units, tooltips, and a visible data range.
- Distinguish live, recorded, stale, provisional, and unavailable values.
- Prefer progressive loading and clear empty/error states over blank panels.

## Navigation and interaction

- Use hierarchical drill-down from Overview to Operating, Detail, and Reference displays.
- Keep navigation consistent across views and provide direct links to diagnostics and alarms.
- Use faceplates or modal detail views for register metadata and live previews.
- Keep unavailable actions visible but clearly disabled; do not hide system state.
- Popups must be movable or dismissible and must not obscure critical context.

## Alarm integration

- Alarm colors are reserved for alarms, never decoration or ordinary status.
- Show alarm priority and state with text and visual distinction.
- Make the alarm summary reachable from every primary display.

## Performance

- Target display call-up within 3–5 seconds and refresh at process-appropriate intervals of roughly 1–5 seconds.
- Show the display structure first and populate remote data progressively.
