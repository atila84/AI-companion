interface PortraitProps {
  name: string;
  /** Names a file shipped with the app. Anything that is not a plain word is ignored, never used as an address. */
  avatarKey?: string;
  small?: boolean;
}

/** A character's face, or their initial when they have none. Decorative: the name is always beside it. */
export function Portrait({ name, avatarKey, small = false }: PortraitProps): React.JSX.Element {
  const known = avatarKey !== undefined && /^[a-z]+$/.test(avatarKey);
  return (
    <span className={small ? "avatar" : "portrait"} aria-hidden="true">
      {known ? <img src={`/portraits/${avatarKey}.jpg`} alt="" loading="lazy" /> : name.charAt(0).toUpperCase()}
    </span>
  );
}
