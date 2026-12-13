package me.biquaternions.physicsrecorder.ui;

import java.util.List;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.GuiIngame;
import net.minecraft.util.ChatComponentText;
import net.minecraft.util.EnumChatFormatting;

/**
 * Prints the recorder's lines into the chat window. Nothing is sent to the server. Main thread
 * only (the chat window is not thread safe).
 */
public final class ChatOutput {

    private static final String PREFIX = EnumChatFormatting.DARK_AQUA + "[PRC] "
            + EnumChatFormatting.RESET;

    /**
     * Development aid: when set, every printed line is also added here without formatting
     * codes. Main thread only.
     */
    public static List<String> tap;

    private ChatOutput() {
    }

    public static void print(RecorderActions.Reply reply) {
        for (String line : reply.lines) {
            print(line, reply.error);
        }
    }

    public static void print(String line, boolean error) {
        List<String> tapped = tap;
        if (tapped != null) {
            tapped.add(line);
        }
        GuiIngame gui = Minecraft.getMinecraft().ingameGUI;
        if (gui == null) {
            return;
        }
        String text = PREFIX + (error ? EnumChatFormatting.RED.toString() : "") + line;
        gui.getChatGUI().printChatMessage(new ChatComponentText(text));
    }
}
