import java.io.PrintWriter;
import java.util.ArrayList;
import java.util.List;
import java.util.stream.Collectors;
import java.util.stream.Stream;
import org.junit.platform.engine.discovery.DiscoverySelectors;
import org.junit.platform.launcher.Launcher;
import org.junit.platform.launcher.LauncherDiscoveryRequest;
import org.junit.platform.launcher.core.LauncherDiscoveryRequestBuilder;
import org.junit.platform.launcher.core.LauncherFactory;
import org.junit.platform.launcher.listeners.SummaryGeneratingListener;

/**
 * Runs the named test classes with the JUnit launcher and prints failures by test name: FAIL for an
 * assertion failure in a test, ERROR for anything else (another exception, a timeout, a class-level
 * failure). fast-mutate.py counts only FAIL as a kill. Exits 0 when all passed, 1 on a failure and 2
 * when no test started (a wrong class, or only disabled tests).
 */
public final class RunTests {
  /** Runs the classes named in {@code args}, prints up to 8 failures and exits with 0, 1 or 2. */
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
    List<String> asserted = new ArrayList<>();
    List<String> errors = new ArrayList<>();
    for (var f : summary.getFailures()) {
      var id = f.getTestIdentifier();
      Throwable e = f.getException();
      String line =
          (id.getDisplayName() + " :: " + e + " " + e.getCause())
              .lines()
              .limit(6)
              .collect(Collectors.joining(" | "));
      if (id.isTest() && isAssertion(e)) {
        asserted.add("FAIL " + line);
      } else {
        errors.add("ERROR " + line);
      }
    }
    int failed = asserted.size() + errors.size();
    System.out.println("TESTS " + summary.getTestsStartedCount() + " FAILED " + failed);
    // Assertion failures first, so that the limit never cuts them off.
    Stream.concat(asserted.stream(), errors.stream()).limit(8).forEach(System.out::println);
    if (failed == 0 && summary.getTestsStartedCount() == 0) {
      System.exit(2);
    }
    System.exit(failed == 0 ? 0 : 1);
  }

  private static boolean isAssertion(Throwable thrown) {
    int depth = 0;
    for (Throwable t = thrown; t != null && depth < 10; t = t.getCause(), depth++) {
      if (t instanceof AssertionError) {
        return true;
      }
    }
    return false;
  }
}
