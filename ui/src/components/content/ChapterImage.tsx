import { ImageOff } from "lucide-react";
import { useState } from "react";

type ChapterImageProps = {
  src: string;
  alt: string;
  caption?: string;
  attribution?: string;
  aspect?: "wide" | "standard" | "square" | "portrait";
};

export function ChapterImage({ src, alt, caption, attribution, aspect = "wide" }: ChapterImageProps) {
  const [failed, setFailed] = useState(false);

  return (
    <figure className={`chapter-image chapter-image--${aspect}`}>
      {failed ? (
        <div className="image-fallback" role="img" aria-label={alt}>
          <ImageOff size={22} aria-hidden="true" />
          <span>{alt}</span>
        </div>
      ) : (
        <img src={src} alt={alt} onError={() => setFailed(true)} />
      )}
      {(caption || attribution) && (
        <figcaption>
          {caption && <span>{caption}</span>}
          {attribution && <small>{attribution}</small>}
        </figcaption>
      )}
    </figure>
  );
}
