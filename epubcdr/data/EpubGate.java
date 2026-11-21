import java.io.*;
import com.adobe.epubcheck.api.EpubCheck;
import com.adobe.epubcheck.util.DefaultReportImpl;

class EpubGate {
    public static void main(String[] args) throws Exception {
        PrintStream protocol = System.out;
        System.setOut(System.err);
        BufferedReader reader = new BufferedReader(new InputStreamReader(System.in));
        for (String name; (name=reader.readLine()) != null;) {
            try {
                DefaultReportImpl report = new DefaultReportImpl(name);
                new EpubCheck(new File(name),report).check();
                protocol.println(report.getFatalErrorCount()+" "+report.getErrorCount());
            } catch (Throwable e) {
                protocol.println("FAILED");
            }
            protocol.flush();
        }
    }
}
