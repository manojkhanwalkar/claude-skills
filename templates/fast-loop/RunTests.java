import java.io.PrintWriter;
import java.util.ArrayList;
import java.util.List;
import org.junit.platform.engine.discovery.DiscoverySelectors;
import org.junit.platform.launcher.Launcher;
import org.junit.platform.launcher.LauncherDiscoveryRequest;
import org.junit.platform.launcher.core.LauncherDiscoveryRequestBuilder;
import org.junit.platform.launcher.core.LauncherFactory;
import org.junit.platform.launcher.listeners.SummaryGeneratingListener;

/** Runs the named test classes with the JUnit launcher and prints failures by test name. */
public final class RunTests {
  public static void main(String[] args) {
    var selectors = new ArrayList<org.junit.platform.engine.DiscoverySelector>();
    for (String a : args) {
      selectors.add(DiscoverySelectors.selectClass(a));
    }
    LauncherDiscoveryRequest request =
        LauncherDiscoveryRequestBuilder.request().selectors(selectors).build();
    Launcher launcher = LauncherFactory.create();
    var listener = new SummaryGeneratingListener();
    launcher.execute(request, listener);
    var summary = listener.getSummary();
    List<String> failed = new ArrayList<>();
    summary.getFailures().forEach(f -> failed.add(f.getTestIdentifier().getDisplayName()
        + " :: " + (String.valueOf(f.getException()) + " " + String.valueOf(f.getException().getCause())).lines().limit(6).reduce("", (a, b) -> a.isEmpty() ? b : a + " | " + b)));
    System.out.println("TESTS " + summary.getTestsFoundCount() + " FAILED " + failed.size());
    failed.stream().limit(8).forEach(s -> System.out.println("FAIL " + s));
    System.exit(failed.isEmpty() ? 0 : 1);
  }
}
