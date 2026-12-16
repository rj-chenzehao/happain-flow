import { useFeaturesQuery } from "@/core/features/query";
import { isStaticWebsiteOnly } from "@/core/static-mode";

export function useVoiceInputCapability(enabled: boolean) {
  const available = enabled && !isStaticWebsiteOnly();
  const { data, isSuccess } = useFeaturesQuery(
    (features) => features.voice_input,
    { enabled: available },
  );
  const feature = available && isSuccess ? data : undefined;
  if (
    feature?.enabled !== true ||
    !Number.isInteger(feature.max_audio_bytes) ||
    feature.max_audio_bytes <= 0 ||
    !Number.isInteger(feature.max_duration_seconds) ||
    feature.max_duration_seconds <= 0
  )
    return null;
  return feature;
}
