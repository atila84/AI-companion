interface PortraitProps {
  name: string;
  /** Names a file shipped with the app. Anything that is not a plain word is ignored, never used as an address. */
  avatarKey?: string;
  small?: boolean;
}

/** Where the face is in each picture, so a round avatar shows the face and not the scenery. */
const FACE: Record<string, string> = {
  mara: "76% 27%", nora: "55% 50%", iris: "56% 56%", zara: "50% 50%",
};

/** A character's face, or their initial when they have none. Decorative: the name is always beside it. */
export function Portrait({ name, avatarKey, small = false }: PortraitProps): React.JSX.Element {
  const known = avatarKey !== undefined && /^[a-z]+$/.test(avatarKey);
  const focus = small && known ? FACE[avatarKey] : undefined;
  return (
    <span className={small ? "avatar" : "portrait"} aria-hidden="true">
      {known ? <img src={`/portraits/${avatarKey}.jpg`} alt="" loading="lazy"
          style={focus ? { objectPosition: focus, transformOrigin: focus, transform: "scale(1.9)" } : undefined} /> : name.charAt(0).toUpperCase()}
    </span>
  );
}
