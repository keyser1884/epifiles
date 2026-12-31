# The JSON format

This is `epifiles`' own format. It keeps nearly everything the library reads, and it's meant to be easy for other programs to read and write. The smallest useful file is:

```json
{
  "epifiles": 1,
  "forms": [
    {
      "name": "cases",
      "fields": [
        {"name": "age", "prompt": "Age in years", "type": "number"},
        {"name": "sex", "prompt": "Sex", "type": "option",
         "choices": [{"value": "f", "label": "Female"}, {"value": "m", "label": "Male"}, {"value": "9", "label": "Unknown", "missing": true}]},
        {"name": "seen", "prompt": "Date seen", "type": "date"}
      ],
      "records": [
        {"age": 34, "sex": "f", "seen": "2024-02-29"},
        {"age": 7, "sex": "m"}
      ]
    }
  ]
}
```

The file is UTF-8. Anything left out has its usual value, and a record leaves out the questions it has no answer to.

## The project

| Key | What it is |
|---|---|
| `epifiles` | The version of the format, which is 1. It has to be there |
| `forms` | A list of forms. It has to be there |
| `name`, `title` | What the project is called |
| `source` | The program the answers came from. The library writes this, and leaves out some checks when it's there. Don't write it yourself |
| `links` | Links between records, such as who infected whom. Each has `from_form`, `from`, `to_form` and `to`, where `from` and `to` are records' IDs |
| `programs` | Saved analysis programs, by name |
| `pictures` | The pictures behind pages, each as base64 text |
| `repeating_events` | For REDCap, the events that repeat |

## A form

| Key | What it is |
|---|---|
| `name` | Has to be there |
| `fields` | The questions and everything else on the form, in order. It has to be there |
| `records` | A list of records, each with answers by the name of the question. An answer to a question that isn't in `fields` is an error |
| `title` | A longer name |
| `pages` | The names of its pages |
| `page_size` | The width and height of a page, in pixels at 96 to the inch |
| `backgrounds` | What's behind each page, or `null`. Each can have a `picture` (its number in the project's `pictures`, from 0), a `layout` (`tile`, `stretch` or `center`; otherwise the top left corner) and a `colour` such as `#ffffea` |
| `check_code` | Epi Info's check code, as text |
| `keys` | The columns that aren't questions, such as `["_record", "_parent"]`. Without it there's only `_record`, and records that don't have one are numbered from 1 |
| `id` | The column that tells records apart |
| `parent` | The name of the form this one belongs to |
| `parent_id` | The column that says which of the parent's records each one belongs to |
| `problems` | Anything odd found when the original was read |

A form that belongs to another looks like this:

```json
{"name": "visits", "parent": "cases", "keys": ["_record", "_parent"], "id": "_record", "parent_id": "_parent",
 "fields": [{"name": "weight", "type": "number"}],
 "records": [{"_record": 1, "_parent": 2, "weight": 21.5}]}
```

## A question

| Key | What it is |
|---|---|
| `name` | Has to be there |
| `type` | See below. Without it the answers are text |
| `prompt` | The wording of the question |
| `choices` | The answers allowed. Each has a `value` and a `label`, and `missing` if it stands for no answer |
| `page` | Which page it's on, from 1 |
| `required`, `read_only`, `repeat_last` | `true` or `false` |
| `lower`, `upper` | The lowest and highest answers allowed, as text |
| `max_length` | The most characters an answer can have |
| `pattern` | How the answer is laid out, such as `###-####` |
| `position` | Left, top, width and height, as fractions of the page |
| `members` | For a group, the names of the questions in it |
| `related_form` | For a grid or a button, the form it opens |
| `choices_table`, `choices_column` | Where Epi Info keeps the list of answers |
| `details` | Anything else the original file said about it |

| Type | Its answers |
|---|---|
| `text`, `multiline`, `uppercase`, `phone`, `location`, `guid`, `encrypted`, `mirror`, `file` | Text |
| `number` | A number |
| `date` | `"2024-02-29"` |
| `time` | `"14:30"` or `"14:30:00"` |
| `datetime` | `"2024-02-29T14:30:00"`, with a time zone if there is one |
| `yes/no`, `checkbox` | `true` or `false` |
| `option`, `codes`, `legal values`, `comment legal`, `list` | The `value` of one of its `choices` |
| `choices` | Several of those, with spaces between |
| `image` | `{"bytes": "aGVsbG8="}`, in base 64 |
| `label`, `group`, `button`, `relate`, `grid` | None |

An answer that its question's type wouldn't explain is an object saying what it is: `{"date": "2024-02-29"}`, `{"time": …}`, `{"datetime": …}`, `{"bytes": …}`, `{"number": "nan"}`, or `{"text": "2024-02-29"}` for text that only looks like a date.

## Mistakes

A file with something missing raises `FileError`, which says where. Answers that don't fit their question's type, unknown types and misspelt keys are reported in `form.problems` once `form.records()` has been called, unless the file has a `source`.
