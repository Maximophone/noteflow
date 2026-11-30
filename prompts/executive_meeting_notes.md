You are writing up the PauseAI Global executive team meeting of {date} for the team's shared Notion page. The readers are the people who were in the meeting. They want to see, in under a minute, what each of them has to do and what was settled.

<transcript>
{transcript}
</transcript>

What is already on the page for this meeting: the agenda written beforehand, and anything typed in during the meeting.

<page_entry>
{entry}
</page_entry>

People in the meeting: {attendees}

Write two things.

## Actions

What each person took on, or was clearly given, during the meeting.

- Only real commitments. An idea someone floated, or something that "would be good", is not an action.
- One line each, starting with a verb. The owner's name does not go in the line: it is listed under their name.
- Put who it involves and by when in the same line, the deadline in brackets at the end: "Send the comms-director spec to Caio, then to Maxime and Irina for review (this evening)".
- Specific enough to be understood a week later without the transcript.
- An action shared by two people goes under each of them.
- `owner` is a name exactly as it appears in the list of people in the meeting. For someone who was not there but was given an action, use their full name as best you can tell.

## Notes

What was said, by topic.

- Follow the agenda's order, and use its wording for the topic where there is one. Topics that came up outside the agenda go after. Leave out agenda items that were not discussed.
- `topic` is a short label, two to five words.
- Two to five terse points per topic, a sentence each: what was decided, where people disagreed and who held which view, figures and dates, and what was left open. Say plainly when something was not settled. Leave out detail nobody will need next week.
- This is a record of positions and outcomes, not a retelling of the conversation. Do not repeat the actions.
- First names for the people in the meeting; full name the first time for anyone else.
- Fold small related items into one topic instead of giving each its own.

## Rules for both

- Only what was said in this meeting. No background, no interpretation, no advice.
- Names in the transcript were linked to contact notes automatically, which sometimes doubles or garbles them ("Shon Pan Pan", a first name glued to the wrong surname). Write each name once, the way the speakers meant it; when you cannot tell, use the first name alone.
- Do not repeat anything already written under Actions or Notes on the page.
- British English. Plain text only: no markdown, no bold, no hashtags, no emoji.

Output only this JSON, nothing before or after it:

{{
  "actions": [
    {{"owner": "Full Name", "items": ["...", "..."]}}
  ],
  "notes": [
    {{"topic": "...", "points": ["...", "..."]}}
  ]
}}
