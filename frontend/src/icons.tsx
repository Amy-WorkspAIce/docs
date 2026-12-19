/**
 * Interface icons, drawn to the brand's icon rules: outline, 1.5px stroke, square caps,
 * 24px grid, shown at 16 or 20px in currentColor. The brand has no emoji in the interface.
 */
const PATHS = {
  menu: "M4 6h16M4 12h16M4 18h16",
  move: "M7 4L3 8l4 4M3 8h14M17 20l4-4-4-4M21 16H7",
  edit: "M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4",
  close: "M6 6l12 12M18 6L6 18",
  image: "M3 5h18v14H3zM3 16l5-5 4 4 3-3 6 6M15.5 9.5h.01",
  attach: "M15 7l-6.5 6.5a1.6 1.6 0 0 0 3 2.2L18 9.5a3.2 3.2 0 0 0-5.2-3.8L6.3 12.2a4.8 4.8 0 0 0 7.4 6.1L20 12",
  folder: "M3 6h6l2 2h10v11H3z",
  volume: "M4 9h4l5-4v14l-5-4H4zM16 9a4 4 0 0 1 0 6M18.5 6.5a7.5 7.5 0 0 1 0 11",
  mic: "M9 6a3 3 0 0 1 6 0v5a3 3 0 0 1-6 0zM5 11a7 7 0 0 0 14 0M12 18v3",
  stop: "M7 7h10v10H7z",
  video: "M3 6h13v12H3zM16 10l5-3v10l-5-3",
  external: "M14 4h6v6M20 4l-9 9M18 14v6H4V6h6",
  play: "M7 5l12 7-12 7z",
  restart: "M4 12a8 8 0 1 0 2.3-5.7M4 4v4h4",
  download: "M12 4v11M7 10l5 5 5-5M5 20h14",
  trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13",
  logs: "M5 4h14v16H5zM8 8h8M8 12h8M8 16h5",
  lock: "M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3",
  apps: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
  settings: "M9.91 4.69 L10.09 2.18 L13.91 2.18 L14.09 4.69 L15.68 5.35 L17.59 3.71 L20.29 6.41 L18.65 8.32 L19.31 9.91 L21.82 10.09 L21.82 13.91 L19.31 14.09 L18.65 15.68 L20.29 17.59 L17.59 20.29 L15.68 18.65 L14.09 19.31 L13.91 21.82 L10.09 21.82 L9.91 19.31 L8.32 18.65 L6.41 20.29 L3.71 17.59 L5.35 15.68 L4.69 14.09 L2.18 13.91 L2.18 10.09 L4.69 9.91 L5.35 8.32 L3.71 6.41 L6.41 3.71 L8.32 5.35ZM12 9a3 3 0 1 1 0 6 3 3 0 0 1 0-6z",
  book: "M4 5a2 2 0 0 1 2-2h13v15H6a2 2 0 0 0-2 2zM4 20a2 2 0 0 0 2 2h13v-4M8 7h7",
  send: "M4 12l16-8-6 16-2-7z",
  forward: "M5 5l7 7-7 7M13 5l7 7-7 7",
  check: "M5 13l4 4L19 7",
  undo: "M9 14L4 9l5-5M4 9h10a6 6 0 0 1 0 12h-3",
  plus: "M12 5v14M5 12h14",
  user: "M12 4a4 4 0 1 1 0 8 4 4 0 0 1 0-8zM4 21a8 8 0 0 1 16 0",
  up: "M12 19V5M5 12l7-7 7 7",
  down: "M12 5v14M5 12l7 7 7-7",
  doc: "M6 3h9l4 4v14H6zM14 3v5h5M9 12h7M9 16h7",
  history: "M4 12a8 8 0 1 0 2.3-5.7M4 4v4h4M12 8v4l3 2",
  comment: "M4 5h16v11H9l-5 4z",
  suggest: "M4 20h4L18 10l-4-4L4 16zM13 7l4 4M15 20h5",
  sparkle: "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z",
  users: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2 20a7 7 0 0 1 14 0M16 4a3.5 3.5 0 0 1 0 7M18 13a6 6 0 0 1 4 7",
  search: "M10.5 4a6.5 6.5 0 1 1 0 13 6.5 6.5 0 0 1 0-13zM15.5 15.5L21 21",
  upload: "M12 20V9M7 14l5-5 5 5M5 4h14",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  link: "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1",
  listBullet: "M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01",
  listNumber: "M10 6h10M10 12h10M10 18h10M4 5l1.5-1v5M3.5 14.5c.5-1 2.5-1 2.5.3 0 1-2.5 1.7-2.5 3.2H6",
  listTask: "M10 6h10M10 12h10M10 18h10M3 5l1.5 1.5L7 4M3 11l1.5 1.5L7 10M3 17h4v3H3z",
  quote: "M5 17c0-4 1-7 5-9M14 17c0-4 1-7 5-9M5 17h4v-4H5zM14 17h4v-4h-4z",
  codeBlock: "M8 8l-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14",
  table: "M3 5h18v14H3zM3 10h18M3 15h18M9 5v14M15 5v14",
  rule: "M3 12h18",
  alignLeft: "M4 6h16M4 10h10M4 14h16M4 18h10",
  alignCenter: "M4 6h16M7 10h10M4 14h16M7 18h10",
  alignRight: "M4 6h16M10 10h10M4 14h16M10 18h10",
  redo: "M15 14l5-5-5-5M20 9H10a6 6 0 0 0 0 12h3",
  highlight: "M9 11l-5 5v4h4l5-5M9 11l6-6 4 4-6 6zM14 20h7",
  chevron: "M9 6l6 6-6 6",
  home: "M4 11l8-7 8 7M6 9.5V20h12V9.5",
  share: "M18 8a3 3 0 1 0-2.8-4M6 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM18 22a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM8.6 13.5l6.8 4M15.4 6.5l-6.8 4",
  space: "M4 5h7v6H4zM13 5h7v6h-7zM4 13h7v6H4zM13 13h7v6h-7z",
  orbit: "M12 8.5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7zM2.5 14.6c-.6-2.2 3.3-5 8.7-6.3s10.3-.6 10.9 1.6-3.3 5-8.7 6.3-10.3.6-10.9-1.6z",
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name, size = 16, label }: { name: IconName; size?: number; label?: string }) {
  return (
    <svg
      className="icon"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="square"
      strokeLinejoin="miter"
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    >
      <path d={PATHS[name]} />
    </svg>
  );
}
