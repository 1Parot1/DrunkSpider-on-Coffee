#[path = "width_subset.rs"]
mod width_subset;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    width_subset::main()
}
