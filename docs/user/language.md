# Language

The app ships in six languages: **English**, **Ελληνικά** (Greek),
**Español** (Spanish), **Deutsch** (German), **Français** (French) and
**简体中文** (Chinese, Simplified).

## Changing the language

1. Open **Settings → General** (the first tab).
2. Pick a language from the searchable dropdown — type to filter (e.g. "ελλ"
   finds Ελληνικά). It applies **instantly** — the whole interface switches
   without a reload.
3. Your choice is stored on this device (browser/app window), not in your
   course data. On a shared machine, each user can run their own language.

The same choice is also available as a quick switch: open the **account menu**
at the bottom of the sidebar and pick a language under **Language**. Both
surfaces read and write the one stored interface language.

The **first-run wizard's** welcome step offers the same language dropdown,
so a fresh install can start in your language before anything is set up.

Dates, times and numbers follow the chosen language: plan items show
"Σήμερα" for today in Greek, due cards format per locale, and percentages
and costs use the local separators (e.g. `85 %` in German).

## What stays English

- Brand and product names (Study Assistant, Neuronection, …).
- Technical protocol tokens you interact with directly: tool names in chat
  (`CALC`, `SYMPY`, `FIND`), `OCR`, `FSRS`, LaTeX and Mermaid syntax hints.
- Error detail messages are English machine codes; the UI text around them
  is translated.
- Notification titles, task type and status labels, task descriptions, solve
  step names and calendar statuses are localized from stable server codes. An
  unknown or future server value falls back to its original English text;
  retrieval alert bodies, job stage/error text and API error details stay
  English.
- AI-generated content (lessons, quizzes, flashcards, summaries, hints and
  chat replies) follows the language of your material and messages by default.
  On a self-hosted server, the administrator can set the starting language for
  new study profiles; you can always change it in Settings. Set a study profile default
  under **Settings → Tools → Language**, override it per
  course under **Course → Settings → General → Content language** (inherit,
  automatic, or a fixed language), or pick a language for one generation in the
  quiz, exercise, flashcard, compose and note dialogs; the per-generation
  choice is transient and changes neither the course nor the profile.
  When the content language is a fixed language, the assistant also follows a
  language profile: consistent mathematics terminology, one address form
  (informal Spanish/German/Greek), local decimal and date conventions in prose,
  and correct script rules. Machine-checked values, code and LaTeX always keep
  dot-decimal form.
  Existing lessons and summaries can be translated explicitly from the
  document's ⋯ menu: pick a target language, and the translation arrives as a
  new version marked for review, with the original kept in history. After
  checking it, choose **Mark reviewed** in the document's ⋯ menu to clear the
  review badge. Nothing is translated automatically when you switch
  languages.
  Switching the interface language does not change what the model writes, and
  OCR/transcription keep the language of the source. Internal JSON keys, enum
  values, handles, code and LaTeX stay in their technical form; only the
  human-readable text is translated.

## Missing translations

If a string is missing in your language, it falls back to English. The
language picker only lists languages that are (nearly) fully translated, so
you should never see a mixed interface.
