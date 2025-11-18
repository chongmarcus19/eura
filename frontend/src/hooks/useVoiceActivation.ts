import { useEffect, useState, useCallback } from "react";

interface UseVoiceActivationProps {
  enabled: boolean;
  onActivated: () => void;
}

export function useVoiceActivation({ enabled, onActivated }: UseVoiceActivationProps) {
  const [isListening, setIsListening] = useState(false);
  const [recognition, setRecognition] = useState<any>(null);

  useEffect(() => {
    // Check if browser supports speech recognition
    const SpeechRecognition = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    
    if (!SpeechRecognition) {
      console.warn("Speech recognition not supported in this browser");
      return;
    }

    const recognitionInstance = new SpeechRecognition();
    recognitionInstance.continuous = true;
    recognitionInstance.interimResults = true;
    recognitionInstance.lang = "en-US";

    recognitionInstance.onresult = (event: any) => {
      const last = event.results.length - 1;
      const transcript = event.results[last][0].transcript.toLowerCase().trim();
      
      // Check for wake word
      if (transcript.includes("hey mira")) {
        onActivated();
      }
    };

    recognitionInstance.onerror = (event: any) => {
      console.error("Speech recognition error:", event.error);
      if (event.error === "no-speech") {
        // Restart if no speech detected
        if (enabled && isListening) {
          recognitionInstance.start();
        }
      }
    };

    recognitionInstance.onend = () => {
      // Auto-restart if still enabled
      if (enabled && isListening) {
        try {
          recognitionInstance.start();
        } catch (error) {
          console.error("Error restarting recognition:", error);
        }
      }
    };

    setRecognition(recognitionInstance);

    return () => {
      if (recognitionInstance) {
        recognitionInstance.stop();
      }
    };
  }, []);

  useEffect(() => {
    if (!recognition) return;

    if (enabled && !isListening) {
      try {
        recognition.start();
        setIsListening(true);
      } catch (error) {
        console.error("Error starting recognition:", error);
      }
    } else if (!enabled && isListening) {
      recognition.stop();
      setIsListening(false);
    }
  }, [enabled, recognition, isListening]);

  const stop = useCallback(() => {
    if (recognition && isListening) {
      recognition.stop();
      setIsListening(false);
    }
  }, [recognition, isListening]);

  const start = useCallback(() => {
    if (recognition && !isListening && enabled) {
      try {
        recognition.start();
        setIsListening(true);
      } catch (error) {
        console.error("Error starting recognition:", error);
      }
    }
  }, [recognition, isListening, enabled]);

  return { isListening, stop, start };
}
