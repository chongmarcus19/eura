import { useState, useEffect, useRef } from "react";
import { motion, AnimatePresence } from "motion/react";
import { Mic, Menu, X, Video, MicOff } from "lucide-react";
import { MiraOrb } from "./MiraOrb";
import { Button } from "./ui/button";
import { useVoiceActivation } from "../hooks/useVoiceActivation";
import { toast } from "sonner@2.0.3";

interface MiraLiveProps {
  onMenuClick: () => void;
  voiceActivationEnabled: boolean;
  showGreeting: boolean;
  onDismissGreeting: () => void;
}

export function MiraLive({ onMenuClick, voiceActivationEnabled, showGreeting, onDismissGreeting }: MiraLiveProps) {
  const [orbState, setOrbState] = useState<"idle" | "listening" | "thinking">("idle");
  const [isConversing, setIsConversing] = useState(false);
  const [conversation, setConversation] = useState<Array<{ role: "user" | "mira"; text: string }>>([]);
  const [isMuted, setIsMuted] = useState(false);
  const [showCamera, setShowCamera] = useState(false);
  const [audioLevel, setAudioLevel] = useState(0);
  const audioContextRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const micStreamRef = useRef<MediaStream | null>(null);

  const handleVoiceActivated = () => {
    if (!isMuted) {
      handleAskMira();
      toast.success("Mira is listening...", { duration: 2000 });
    }
  };

  useVoiceActivation({
    enabled: voiceActivationEnabled && !isConversing && !isMuted,
    onActivated: handleVoiceActivated,
  });

  // Setup audio monitoring for orb pulsation
  useEffect(() => {
    if (!isConversing || isMuted) {
      if (micStreamRef.current) {
        micStreamRef.current.getTracks().forEach(track => track.stop());
        micStreamRef.current = null;
      }
      setAudioLevel(0);
      return;
    }

    const setupAudioMonitoring = async () => {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        micStreamRef.current = stream;

        const audioContext = new AudioContext();
        audioContextRef.current = audioContext;
        
        const analyser = audioContext.createAnalyser();
        analyserRef.current = analyser;
        analyser.fftSize = 256;
        
        const source = audioContext.createMediaStreamSource(stream);
        source.connect(analyser);

        const dataArray = new Uint8Array(analyser.frequencyBinCount);
        
        const updateAudioLevel = () => {
          if (!analyserRef.current) return;
          
          analyser.getByteFrequencyData(dataArray);
          const average = dataArray.reduce((a, b) => a + b) / dataArray.length;
          setAudioLevel(average / 255); // Normalize to 0-1
          
          if (isConversing && !isMuted) {
            requestAnimationFrame(updateAudioLevel);
          }
        };
        
        updateAudioLevel();
      } catch (error) {
        console.error("Error accessing microphone:", error);
      }
    };

    setupAudioMonitoring();

    return () => {
      if (micStreamRef.current) {
        micStreamRef.current.getTracks().forEach(track => track.stop());
      }
      if (audioContextRef.current) {
        audioContextRef.current.close();
      }
    };
  }, [isConversing, isMuted]);

  const handleAskMira = () => {
    // If already conversing, stop the conversation
    if (isConversing) {
      setIsConversing(false);
      setOrbState("idle");
      setConversation([]);
      if (micStreamRef.current) {
        micStreamRef.current.getTracks().forEach(track => track.stop());
        micStreamRef.current = null;
      }
      return;
    }

    setOrbState("listening");
    setIsConversing(true);
    
    // Simulate listening
    setTimeout(() => {
      setOrbState("thinking");
      // Mock user query
      const mockQueries = [
        "How does my outfit look?",
        "What should I wear to a wedding?",
        "Can you suggest something casual?",
        "Help me match this top",
      ];
      const randomQuery = mockQueries[Math.floor(Math.random() * mockQueries.length)];
      setConversation([{ role: "user", text: randomQuery }]);
    }, 2000);
    
    // Simulate Mira's response
    setTimeout(() => {
      setOrbState("idle");
      const mockResponses = [
        "Your outfit looks great! The colors complement each other nicely. You might want to add a statement necklace to elevate the look.",
        "For a wedding, I'd suggest a midi dress in a jewel tone. Would you like me to show you some options from your closet?",
        "Let's go casual chic! I'm thinking your white tee with those blue jeans and a blazer. Want to try it?",
        "That top would look amazing with your black pants. Add some gold accessories for a polished finish!",
      ];
      const randomResponse = mockResponses[Math.floor(Math.random() * mockResponses.length)];
      setConversation(prev => [...prev, { role: "mira", text: randomResponse }]);
      
      // End conversation after response
      setTimeout(() => {
        setIsConversing(false);
        setConversation([]);
      }, 5000);
    }, 4000);
  };

  const toggleMute = () => {
    setIsMuted(!isMuted);
    if (!isMuted) {
      toast.info("Microphone muted");
    } else {
      toast.success("Microphone active");
    }
  };

  const toggleCamera = () => {
    setShowCamera(!showCamera);
  };

  return (
    <div className="relative h-screen w-full overflow-hidden bg-[#1C1C20]">
      {/* Mock Camera Preview */}
      <div className="absolute inset-0 bg-gradient-to-br from-[#1C1C20] via-[#0D0D0F] to-[#1C1C20]">
        {/* Camera grid overlay */}
        <div className="absolute inset-0 opacity-5">
          <div className="h-full w-full grid grid-cols-3 grid-rows-3 gap-0">
            {[...Array(9)].map((_, i) => (
              <div key={i} className="border border-[#E6E5E1]/20" />
            ))}
          </div>
        </div>
        
        {/* Animated gradient overlay when idle */}
        {orbState === "idle" && (
          <motion.div
            className="absolute inset-0 bg-gradient-to-br from-[#A2A7F2]/5 via-[#A2A7F2]/10 to-transparent"
            animate={{
              opacity: [0.1, 0.2, 0.1],
            }}
            transition={{
              duration: 4,
              repeat: Infinity,
              ease: "easeInOut",
            }}
          />
        )}
      </div>

      {/* Backdrop for Greeting */}
      <AnimatePresence>
        {showGreeting && (
          <motion.div
            className="absolute inset-0 bg-[#0D0D0F]/60 backdrop-blur-sm z-30"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.3 }}
          />
        )}
      </AnimatePresence>

      {/* Menu Button */}
      <div className={`absolute top-6 left-4 ${showGreeting ? 'z-20' : 'z-20'}`}>
        <Button
          variant="ghost"
          size="icon"
          className="rounded-full bg-[#0D0D0F]/40 backdrop-blur-md text-[#F7F6F3] hover:bg-[#0D0D0F]/60 border border-[#E6E5E1]/10"
          onClick={onMenuClick}
        >
          <Menu className="h-6 w-6" />
        </Button>
      </div>

      {/* Voice Activation Indicator */}
      {voiceActivationEnabled && !isConversing && !showGreeting && !isMuted && (
        <motion.div
          className="absolute top-6 right-4 z-20"
          initial={{ opacity: 0, scale: 0.8 }}
          animate={{ opacity: 1, scale: 1 }}
        >
          <div className="px-4 py-2.5 rounded-full bg-[#A2A7F2]/90 backdrop-blur-md text-[#0D0D0F] flex items-center gap-2 shadow-lg">
            <motion.div
              className="w-2 h-2 rounded-full bg-[#0D0D0F]"
              animate={{
                opacity: [0.5, 1, 0.5],
              }}
              transition={{
                duration: 2,
                repeat: Infinity,
                ease: "easeInOut",
              }}
            />
            <span className="text-sm">Listening for "Hey Mira"</span>
          </div>
        </motion.div>
      )}

      {/* Greeting Overlay - In front of everything */}
      <AnimatePresence>
        {showGreeting && (
          <motion.div
            className="absolute inset-0 flex items-center justify-center z-40 px-6"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.3 }}
          >
            <motion.div
              initial={{ scale: 0.9, y: 20 }}
              animate={{ scale: 1, y: 0 }}
              exit={{ scale: 0.9, y: 20 }}
              transition={{ type: "spring", duration: 0.5 }}
              className="relative bg-[#F7F6F3] backdrop-blur-xl rounded-3xl p-10 shadow-2xl border border-[#E6E5E1] max-w-md w-full"
            >
              <button
                onClick={onDismissGreeting}
                className="absolute top-6 right-6 text-[#1C1C20] hover:text-[#0D0D0F] transition-colors"
              >
                <X className="h-5 w-5" />
              </button>
              
              <div className="text-center">
                <h2 className="text-[#0D0D0F] mb-3">Hi, I'm Mira</h2>
                <p className="text-[#1C1C20] mb-8">
                  Your AI fashion stylist, ready to help you look amazing every day
                </p>
                
                <div className="space-y-5">
                  <div className="inline-flex items-center gap-2 px-5 py-3 rounded-full bg-[#A2A7F2]/10 border border-[#A2A7F2]/30">
                    <Mic className="h-4 w-4 text-[#A2A7F2]" />
                    <p className="text-[#0D0D0F]">
                      {voiceActivationEnabled ? 'Say \"Hey Mira\" to start' : 'Tap the orb to start'}
                    </p>
                  </div>
                  
                  <Button
                    onClick={onDismissGreeting}
                    className="w-full rounded-full bg-[#A2A7F2] hover:bg-[#8A90E5] text-[#F7F6F3] h-12 shadow-lg"
                  >
                    Get Started
                  </Button>
                </div>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Conversation Bubbles */}
      <AnimatePresence>
        {conversation.length > 0 && (
          <motion.div
            className="absolute top-24 left-0 right-0 px-6 z-10 space-y-3"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
          >
            {conversation.map((message, index) => (
              <motion.div
                key={index}
                className={`flex ${message.role === "user" ? "justify-end" : "justify-start"}`}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: index * 0.2 }}
              >
                <div
                  className={`max-w-[80%] p-5 rounded-2xl shadow-lg ${
                    message.role === "user"
                      ? "bg-[#E6E5E1] text-[#0D0D0F] rounded-tr-sm"
                      : "bg-[#A2A7F2] text-[#F7F6F3] rounded-tl-sm"
                  }`}
                >
                  <p>{message.text}</p>
                </div>
              </motion.div>
            ))}
          </motion.div>
        )}
      </AnimatePresence>

      {/* Camera Preview Window */}
      <AnimatePresence>
        {showCamera && (
          <motion.div
            className="absolute bottom-[280px] left-1/2 -translate-x-1/2 z-10"
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 20 }}
          >
            <div className="relative w-48 h-64 rounded-2xl overflow-hidden bg-gradient-to-br from-[#1C1C20] to-[#0D0D0F] border border-[#E6E5E1]/20 shadow-2xl">
              <div className="absolute inset-0 flex items-center justify-center text-[#E6E5E1]/50">
                Camera Preview
              </div>
              <button
                onClick={toggleCamera}
                className="absolute top-2 right-2 p-1.5 rounded-full bg-[#0D0D0F]/70 hover:bg-[#0D0D0F]/90 transition-colors"
              >
                <X className="h-4 w-4 text-[#F7F6F3]" />
              </button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Bottom Controls Container */}
      <div className="absolute bottom-0 left-0 right-0 pb-16 pt-24 bg-gradient-to-t from-[#0D0D0F]/80 via-[#0D0D0F]/40 to-transparent z-10">
        {/* Help Text - Above Orb */}
        {!isConversing && !showGreeting && (
          <motion.p
            className="text-center text-[#E6E5E1]/70 mb-8 px-6"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={{ delay: 0.5 }}
          >
            {voiceActivationEnabled && !isMuted
              ? 'Tap the orb or say \"Hey Mira\" to start a conversation'
              : 'Tap the orb to get styling advice'}
          </motion.p>
        )}
        
        {isConversing && (
          <motion.p
            className="text-center text-[#E6E5E1]/50 mb-6 px-6"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
          >
            Tap the orb to stop
          </motion.p>
        )}

        {/* Mira Orb with audio-reactive pulsation */}
        <motion.div
          className="flex justify-center"
          initial={{ scale: 0, opacity: 0 }}
          animate={{ 
            scale: isConversing ? 1 + (audioLevel * 0.2) : 1, 
            opacity: 1 
          }}
          transition={{ delay: 0.2, type: "spring" }}
        >
          <MiraOrb state={orbState} size="lg" onClick={handleAskMira} />
        </motion.div>
      </div>
    </div>
  );
}