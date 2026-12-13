package me.biquaternions.physicsrecorder.ui;

import java.util.List;
import me.biquaternions.physicsrecorder.capture.CaptureController;
import net.minecraft.command.CommandBase;
import net.minecraft.command.ICommandSender;
import net.minecraft.util.BlockPos;

/**
 * The client command {@code /prc}. Registered with Forge's client command handler, so it runs on
 * the main thread and never reaches the server. A failure inside ends in
 * {@link CaptureController#fail}; the sender is never used, so the command also works without a
 * player (in the main menu).
 */
public final class PrcCommand extends CommandBase {

    public static final String NAME = "prc";

    private final CaptureController controller;
    private final RecorderActions actions;

    public PrcCommand(CaptureController controller, RecorderActions actions) {
        this.controller = controller;
        this.actions = actions;
    }

    @Override
    public String getCommandName() {
        return NAME;
    }

    @Override
    public String getCommandUsage(ICommandSender sender) {
        return CommandParser.USAGE;
    }

    @Override
    public int getRequiredPermissionLevel() {
        return 0;
    }

    @Override
    public boolean canCommandSenderUseCommand(ICommandSender sender) {
        return true;
    }

    @Override
    public void processCommand(ICommandSender sender, String[] args) {
        try {
            ChatOutput.print(actions.run(CommandParser.parse(args)));
        } catch (Throwable t) {
            controller.fail(t);
        }
    }

    @Override
    public List<String> addTabCompletionOptions(ICommandSender sender, String[] args,
            BlockPos pos) {
        try {
            return CommandParser.complete(args);
        } catch (Throwable t) {
            controller.fail(t);
            return null;
        }
    }
}
