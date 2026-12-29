import {
  compactText,
  hasImageExtension,
  imageAttachmentsFromContent,
  isImageSource,
  isRecord,
  numberValue,
  pretty,
  stringValue,
  textFromContentBlocks,
} from "../core/jsonl.ts";
import type {
  JsonlRecord,
  SessionDocument,
  SessionEvent,
  SessionImage,
  SessionImporter,
} from "../core/types.ts";

function isoFromEpochMillis(value: unknown): string | undefined {
  const millis = numberValue(value);
  if (millis === undefined) {
    return undefined;
  }
  const date = new Date(millis);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

function timestampOf(
  entry: Record<string, unknown>,
  message?: Record<string, unknown>,
): string | undefined {
  return (
    stringValue(entry.timestamp) ??
    stringValue(entry.createdAt) ??
    stringValue(entry.updatedAt) ??
    isoFromEpochMillis(message?.timestamp)
  );
}

function arrayOrSingle(value: unknown): unknown[] {
  return Array.isArray(value) ? value : value === undefined || value === null ? [] : [value];
}

function indexedStrings(
  message: Record<string, unknown>,
  keys: string[],
): Array<string | undefined> {
  const lists = keys.map((key) => arrayOrSingle(message[key]));
  const length = Math.max(0, ...lists.map((list) => list.length));
  const result: Array<string | undefined> = [];
  for (let index = 0; index < length; index += 1) {
    const value = lists
      .map((list) => list[index])
      .find((item): item is string => typeof item === "string" && item.trim().length > 0);
    result.push(value);
  }
  return result;
}

function imagesFromMessageMedia(message: Record<string, unknown>): SessionImage[] {
  const paths = indexedStrings(message, [
    "MediaPaths",
    "mediaPaths",
    "media_paths",
    "MediaPath",
    "mediaPath",
    "media_path",
  ]);
  const urls = indexedStrings(message, [
    "MediaUrls",
    "mediaUrls",
    "media_urls",
    "MediaUrl",
    "mediaUrl",
    "media_url",
  ]);
  const types = indexedStrings(message, [
    "MediaTypes",
    "mediaTypes",
    "media_types",
    "MediaType",
    "mediaType",
    "media_type",
  ]);
  const length = Math.max(paths.length, urls.length, types.length);
  if (length === 0) {
    return [];
  }
  const refCount = Array.from({ length }, (_, index) => paths[index] ?? urls[index]).filter(
    Boolean,
  ).length;
  const typeCount = types.filter(Boolean).length;
  const typesAreAligned = typeCount === refCount;
  const seen = new Set<string>();
  const images: SessionImage[] = [];
  for (let index = 0; index < length; index += 1) {
    const src = paths[index] ?? urls[index];
    if (!src || seen.has(src)) {
      continue;
    }
    const detail = typesAreAligned ? types[index] : undefined;
    const imageLike =
      isImageSource(src) && (detail?.startsWith("image/") === true || hasImageExtension(src));
    if (imageLike) {
      images.push({ src, alt: `Image ${index + 1}`, detail });
      seen.add(src);
    }
  }
  return images;
}

function textFromPiBlocks(blocks: unknown[]): string {
  const parts: string[] = [];
  for (const block of blocks) {
    if (typeof block === "string") {
      const text = block.trim();
      if (text) {
        parts.push(text);
      }
      continue;
    }
    if (!isRecord(block) || stringValue(block.type) !== "text") {
      continue;
    }
    const text = stringValue(block.text);
    if (text) {
      parts.push(text);
    }
  }
  return compactText(parts);
}

function trailingMemoryCitations(text: string): { text: string; citations: string[] } | undefined {
  const citationPattern = /<oai-mem-citation>[\s\S]*?<\/oai-mem-citation>/gu;
  const matches = [...text.matchAll(citationPattern)];
  if (!matches.length) {
    return undefined;
  }
  let footerStart = text.length;
  const citations: string[] = [];
  for (let index = matches.length - 1; index >= 0; index -= 1) {
    const match = matches[index];
    const matchEnd = match.index + match[0].length;
    if (text.slice(matchEnd, footerStart).trim()) {
      break;
    }
    citations.unshift(match[0].trim());
    footerStart = match.index;
  }
  if (!citations.length) {
    return undefined;
  }
  return {
    text: text
      .slice(0, footerStart)
      .replace(/\n{3,}/gu, "\n\n")
      .trim(),
    citations,
  };
}

function expandPiMemoryCitations(events: SessionEvent[]): SessionEvent[] {
  const combined = compactText(
    events
      .filter((event) => event.kind === "message" && event.role === "assistant")
      .map((event) => event.text),
  );
  const footer = trailingMemoryCitations(combined);
  if (!footer) {
    return events;
  }

  const pending = [...footer.citations];
  const stripped = new Map<number, { text: string; citations: string[] }>();
  for (let index = events.length - 1; index >= 0 && pending.length; index -= 1) {
    const event = events[index];
    if (event.kind !== "message" || event.role !== "assistant") {
      continue;
    }
    const segmentFooter = trailingMemoryCitations(event.text);
    if (!segmentFooter) {
      if (event.text.trim()) {
        break;
      }
      continue;
    }
    const taken = segmentFooter.citations;
    if (taken.length > pending.length || taken.some((citation, offset) => citation !== pending[pending.length - taken.length + offset])) {
      break;
    }
    pending.splice(pending.length - taken.length, taken.length);
    stripped.set(index, { text: segmentFooter.text, citations: taken });
  }
  if (pending.length) {
    return events;
  }

  const result: SessionEvent[] = [];
  for (const [index, event] of events.entries()) {
    const replacement = stripped.get(index);
    if (!replacement) {
      result.push(event);
      continue;
    }
    if (replacement.text || event.images?.length) {
      result.push({ ...event, text: replacement.text });
    }
    for (const [citationIndex, citation] of replacement.citations.entries()) {
      result.push({
        id: `${event.id}-memory-${citationIndex + 1}`,
        kind: "memory",
        role: "memory",
        title: "Memory note",
        text: citation,
        timestamp: event.timestamp,
        raw: event.raw,
      });
    }
  }
  return result;
}

function eventsFromMessage(record: JsonlRecord, entry: Record<string, unknown>): SessionEvent[] {
  const message = isRecord(entry.message) ? entry.message : undefined;
  if (!message) {
    return [];
  }
  const role = stringValue(message.role) ?? "unknown";
  const timestamp = timestampOf(entry, message);
  const baseId = stringValue(entry.id) ?? `pi-${record.line}`;

  if (role === "toolResult") {
    const images = [
      ...imageAttachmentsFromContent(message.content),
      ...imagesFromMessageMedia(message),
    ];
    const text = textFromContentBlocks(message.content) || (images.length ? "" : pretty(message));
    return [
      {
        id: baseId,
        kind: "tool_result",
        title: stringValue(message.toolCallId)
          ? `tool result: ${stringValue(message.toolCallId)}`
          : "tool result",
        text,
        images: images.length ? images : undefined,
        timestamp,
        callId: stringValue(message.toolCallId),
        toolName: stringValue(message.toolName),
        status: message.isError === true ? "error" : "ok",
        raw: entry,
      },
    ];
  }

  const events: SessionEvent[] = [];
  const content = message.content;
  const mediaImages = imagesFromMessageMedia(message);
  const messageKind = role === "system" ? "system" : "message";

  function attachMediaImages() {
    if (!mediaImages.length) {
      return;
    }
    const firstMessage = events.find((event) => event.kind === "message" || event.kind === "system");
    if (firstMessage) {
      firstMessage.images = [...(firstMessage.images ?? []), ...mediaImages];
      return;
    }
    events.unshift({
      id: baseId,
      kind: messageKind,
      role,
      title: role,
      text: "",
      images: mediaImages,
      timestamp,
      raw: entry,
    });
  }

  if (!Array.isArray(content)) {
    const images = [...imageAttachmentsFromContent(content), ...mediaImages];
    const text = typeof content === "string" ? compactText([content]) : "";
    if (text || images.length > 0) {
      events.push({
        id: baseId,
        kind: messageKind,
        role,
        title: role,
        text,
        images: images.length ? images : undefined,
        timestamp,
        raw: entry,
      });
    }
    return expandPiMemoryCitations(events);
  }

  const segment: unknown[] = [];
  let messageIndex = 0;
  let blockIndex = 0;

  function flushMessage() {
    if (!segment.length) {
      return;
    }
    const blocks = segment.splice(0);
    const text = textFromPiBlocks(blocks);
    const images = imageAttachmentsFromContent(blocks);
    if (!text && !images.length) {
      return;
    }
    events.push({
      id: messageIndex ? `${baseId}-text-${messageIndex}` : baseId,
      kind: messageKind,
      role,
      title: role,
      text,
      images: images.length ? images : undefined,
      timestamp,
      raw: messageIndex ? blocks : entry,
    });
    messageIndex++;
  }

  for (const block of content) {
    if (!isRecord(block) || (block.type !== "thinking" && block.type !== "toolCall")) {
      if (isRecord(block) || typeof block === "string") {
        segment.push(block);
      }
      continue;
    }
    flushMessage();
    const type = stringValue(block.type);
    if (type === "thinking") {
      const text = stringValue(block.thinking) ?? stringValue(block.text);
      if (!text) {
        continue;
      }
      events.push({
        id: `${baseId}-thinking-${blockIndex++}`,
        kind: "reasoning",
        title: "thinking",
        text,
        timestamp,
        raw: block,
      });
      continue;
    }
    const name = stringValue(block.name) ?? "toolCall";
    events.push({
      id: `${baseId}-tool-${blockIndex++}`,
      kind: "tool_call",
      title: `tool call: ${name}`,
      text: pretty(block.arguments ?? block.input),
      timestamp,
      callId: stringValue(block.id),
      toolName: name,
      status: "running",
      raw: block,
    });
  }

  flushMessage();
  attachMediaImages();
  return expandPiMemoryCitations(events);
}

export const piOpenClawImporter: SessionImporter = {
  format: "pi-openclaw",
  detect(records) {
    return records.some((record) => {
      if (!isRecord(record.value)) {
        return false;
      }
      return (
        record.value.type === "session" ||
        (record.value.type === "message" && isRecord(record.value.message))
      );
    });
  },
  parse(records, sourcePath) {
    const meta: SessionDocument["meta"] = {};
    const warnings: string[] = [];
    const events: SessionEvent[] = [];

    for (const record of records) {
      if (!isRecord(record.value)) {
        continue;
      }
      const type = stringValue(record.value.type);
      if (type === "session") {
        for (const [key, value] of Object.entries(record.value)) {
          if (
            typeof value === "string" ||
            typeof value === "number" ||
            typeof value === "boolean"
          ) {
            meta[key] = value;
          }
        }
        continue;
      }
      if (type === "message") {
        events.push(...eventsFromMessage(record, record.value));
        continue;
      }
      if (type === "label") {
        continue;
      }
      events.push({
        id: stringValue(record.value.id) ?? `pi-${record.line}`,
        kind: "event",
        title: type ? `entry: ${type}` : "entry",
        text: pretty(record.value),
        timestamp: timestampOf(record.value),
        raw: record.value,
      });
    }

    if (events.length === 0) {
      warnings.push("no Pi/OpenClaw message events found");
    }

    const title =
      stringValue(meta.id) ??
      (sourcePath ? sourcePath.split(/[\\/]/u).pop() : undefined) ??
      "OpenClaw session";
    return {
      format: "pi-openclaw",
      title,
      sourcePath,
      meta,
      events,
      warnings,
    };
  },
};
