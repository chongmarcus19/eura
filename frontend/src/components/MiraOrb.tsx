import { motion } from "motion/react";

interface MiraOrbProps {
  state?: "idle" | "listening" | "thinking";
  size?: "sm" | "md" | "lg";
  onClick?: () => void;
}

export function MiraOrb({ state = "idle", size = "md", onClick }: MiraOrbProps) {
  const sizeClasses = {
    sm: "w-12 h-12",
    md: "w-20 h-20",
    lg: "w-32 h-32",
  };

  const pulseAnimation = {
    idle: {
      scale: [1, 1.05, 1],
      opacity: [0.8, 1, 0.8],
    },
    listening: {
      scale: [1, 1.15, 1],
      opacity: [1, 0.7, 1],
    },
    thinking: {
      scale: [1, 1.08, 1.03, 1],
      opacity: [0.9, 1, 0.95, 0.9],
    },
  };

  return (
    <motion.div
      className={`${sizeClasses[size]} relative cursor-pointer`}
      onClick={onClick}
      whileTap={{ scale: 0.95 }}
    >
      {/* Outer glow rings - periwinkle */}
      <motion.div
        className="absolute inset-0 rounded-full bg-[#A2A7F2] blur-xl opacity-40"
        animate={pulseAnimation[state]}
        transition={{
          duration: state === "listening" ? 1 : 2,
          repeat: Infinity,
          ease: "easeInOut",
        }}
      />
      
      {/* Middle ring */}
      <motion.div
        className="absolute inset-2 rounded-full bg-[#A2A7F2] blur-md opacity-60"
        animate={pulseAnimation[state]}
        transition={{
          duration: state === "listening" ? 1.2 : 2.3,
          repeat: Infinity,
          ease: "easeInOut",
          delay: 0.1,
        }}
      />
      
      {/* Core orb - solid periwinkle */}
      <motion.div
        className="absolute inset-4 rounded-full bg-[#A2A7F2] shadow-lg"
        animate={{
          rotate: 360,
        }}
        transition={{
          duration: 20,
          repeat: Infinity,
          ease: "linear",
        }}
      />
      
      {/* Inner highlight - soft glow */}
      <div className="absolute inset-6 rounded-full bg-gradient-to-br from-white/30 to-transparent" />
      
      {/* Listening ripple effect */}
      {state === "listening" && (
        <motion.div
          className="absolute inset-0 rounded-full border-2 border-[#A2A7F2]"
          initial={{ scale: 1, opacity: 0.8 }}
          animate={{ scale: 1.8, opacity: 0 }}
          transition={{
            duration: 1.5,
            repeat: Infinity,
            ease: "easeOut",
          }}
        />
      )}
    </motion.div>
  );
}
