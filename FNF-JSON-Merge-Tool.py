import os
import time
import ijson
import orjson

# ============================================================
# FILE PATHS
# ============================================================

main_chart_path = r"Your main json path"

secondary_chart_path = r"Your second json path"

output_path = r"Your json output path"

temp_path = output_path + ".tmp"

start_time = time.time()

# ============================================================
# SETTINGS
# ============================================================

PROGRESS_INTERVAL = 0.5

# ============================================================
# STREAMING SECTION PARSER
# ============================================================

def parse_value(parser, first_event):
    prefix, event, value = first_event

    if event == "start_map":
        result = {}

        for item in parser:
            if item[1] == "end_map":
                break

            if item[1] == "map_key":
                key = item[2]
                child = next(parser)
                result[key] = parse_value(parser, child)

        return result

    elif event == "start_array":
        result = []

        for item in parser:
            if item[1] == "end_array":
                break

            result.append(parse_value(parser, item))

        return result

    return value


def iter_chart_sections(path):

    with open(path, "rb") as f:

        parser = iter(ijson.parse(f, use_float=True))

        for item in parser:

            prefix, event, value = item

            if prefix in ("notes", "song.notes") and event == "start_array":

                for section in parser:

                    if section[1] == "end_array":
                        return

                    yield parse_value(parser, section)

                return


# ============================================================
# PROGRESS DISPLAY
# ============================================================

def show_progress(stats, output):

    elapsed = time.time() - start_time

    if elapsed <= 0:
        elapsed = 0.001

    sections = stats["sections"]
    notes = stats["main_notes"] + stats["secondary_notes"]

    speed = sections / elapsed
    output_size = output.tell()

    print(
        f"\rSections: {sections:,}"
        f" | Notes: {notes:,}"
        f" | Output: {output_size / (1024**2):,.1f} MB"
        f" | Speed: {speed:,.1f} sections/s"
        f" | Time: {elapsed:.1f}s",
        end="",
        flush=True
    )


# ============================================================
# MERGE AND WRITE SECTIONS
# ============================================================

def merge_notes_array(parser, output, secondary_sections, stats):

    output.write(b"[")

    first = True
    last_update = time.monotonic()

    for item in parser:

        if item[1] == "end_array":
            break

        main_section = parse_value(parser, item)

        secondary_section = next(secondary_sections, None)

        if secondary_section is not None:

            main_notes = main_section.get("sectionNotes", [])
            secondary_notes = secondary_section.get("sectionNotes", [])

            stats["main_notes"] += len(main_notes)
            stats["secondary_notes"] += len(secondary_notes)

            main_section.setdefault("sectionNotes", []).extend(
                secondary_notes
            )

            main_section["mustHitSection"] = secondary_section.get(
                "mustHitSection",
                main_section.get("mustHitSection", False)
            )

        else:

            stats["main_notes"] += len(
                main_section.get("sectionNotes", [])
            )

        if not first:
            output.write(b",")

        output.write(orjson.dumps(main_section))
        first = False

        stats["sections"] += 1

        if time.monotonic() - last_update >= PROGRESS_INTERVAL:
            show_progress(stats, output)
            last_update = time.monotonic()

    # Append remaining secondary sections

    for secondary_section in secondary_sections:

        if secondary_section is None:
            break

        secondary_notes = secondary_section.get("sectionNotes", [])

        stats["secondary_notes"] += len(secondary_notes)

        new_section = {
            "sectionNotes": secondary_notes,
            "mustHitSection": secondary_section.get(
                "mustHitSection", False
            )
        }

        if not first:
            output.write(b",")

        output.write(orjson.dumps(new_section))
        first = False

        stats["sections"] += 1

        if time.monotonic() - last_update >= PROGRESS_INTERVAL:
            show_progress(stats, output)
            last_update = time.monotonic()

    output.write(b"]")

    show_progress(stats, output)
    print()


# ============================================================
# STREAMING JSON WRITER
# ============================================================

def write_json(parser, first_event, output, path, secondary_sections, state, stats):

    prefix, event, value = first_event

    if event == "start_map":

        output.write(b"{")
        first = True

        for item in parser:

            if item[1] == "end_map":
                break

            if item[1] == "map_key":

                if not first:
                    output.write(b",")

                output.write(orjson.dumps(item[2]))
                output.write(b":")

                child = next(parser)

                write_json(
                    parser,
                    child,
                    output,
                    path + (item[2],),
                    secondary_sections,
                    state,
                    stats
                )

                first = False

        output.write(b"}")

    elif event == "start_array":

        # Find the main chart's notes array
        if path in (("notes",), ("song", "notes")) and not state["merged"]:

            state["merged"] = True

            merge_notes_array(
                parser,
                output,
                secondary_sections,
                stats
            )

        else:

            output.write(b"[")

            first = True
            index = 0

            for item in parser:

                if item[1] == "end_array":
                    break

                if not first:
                    output.write(b",")

                write_json(
                    parser,
                    item,
                    output,
                    path + (index,),
                    secondary_sections,
                    state,
                    stats
                )

                first = False
                index += 1

            output.write(b"]")

    else:

        output.write(orjson.dumps(value))


# ============================================================
# MAIN PROGRAM
# ============================================================

def main():

    print("=" * 65)
    print("             HIGH-SPEED STREAMING JSON MERGER")
    print("=" * 65)

    if not os.path.isfile(main_chart_path):
        raise FileNotFoundError(main_chart_path)

    if not os.path.isfile(secondary_chart_path):
        raise FileNotFoundError(secondary_chart_path)

    if os.path.abspath(output_path) in (
        os.path.abspath(main_chart_path),
        os.path.abspath(secondary_chart_path)
    ):
        raise ValueError("Output cannot overwrite input files!")

    print("\nMain chart:      {:.2f} GB".format(
        os.path.getsize(main_chart_path) / (1024**3)
    ))

    print("Secondary chart: {:.2f} GB".format(
        os.path.getsize(secondary_chart_path) / (1024**3)
    ))

    print("\nStarting streaming merge...")

    stats = {
        "sections": 0,
        "main_notes": 0,
        "secondary_notes": 0
    }

    state = {"merged": False}

    secondary_sections = iter_chart_sections(secondary_chart_path)

    try:

        with open(main_chart_path, "rb") as source:

            parser = iter(ijson.parse(source, use_float=True))

            first_event = next(parser)

            with open(temp_path, "wb", buffering=1024 * 1024) as output:

                write_json(
                    parser,
                    first_event,
                    output,
                    (),
                    secondary_sections,
                    state,
                    stats
                )

        if not state["merged"]:
            raise ValueError("Main chart has no supported notes array!")

        # Replace output only after successful writing
        os.replace(temp_path, output_path)

    except Exception:

        if os.path.exists(temp_path):
            os.remove(temp_path)

        raise

    finally:
        secondary_sections.close()

    elapsed = time.time() - start_time

    print("\n" + "=" * 65)
    print("                    MERGE RESULTS")
    print("=" * 65)

    print(f"Total sections:  {stats['sections']:,}")
    print(f"Main notes:      {stats['main_notes']:,}")
    print(f"Secondary notes: {stats['secondary_notes']:,}")

    print(
        f"Final notes:     "
        f"{stats['main_notes'] + stats['secondary_notes']:,}"
    )

    print(
        f"\nOutput size: "
        f"{os.path.getsize(output_path) / (1024**3):.2f} GB"
    )

    print(f"Output: {output_path}")
    print(f"Elapsed time: {elapsed:.2f} seconds")

    print("\nSuccessfully merged both charts!")
    print("=" * 65)


if __name__ == "__main__":
    main()
